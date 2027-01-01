import io
import os
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from common.retention import delete_old_data

from .models import Donation, GiftProof

User = get_user_model()
PROOFS = '/api/donations/proofs/'
LIST = '/api/donations/'


def picture(kind='JPEG', size=(1170, 2532), colour='blue', **extra):
    out = io.BytesIO()
    Image.new('RGB', size, colour).save(out, kind, **extra)
    return SimpleUploadedFile(f'receipt.{kind.lower()}', out.getvalue(), f'image/{kind.lower()}')


def file(content):
    return SimpleUploadedFile('receipt.jpg', content, 'image/jpeg')


class GiftProofTests(APITestCase):
    def setUp(self):
        cache.clear()

    def as_user(self, role):
        user = User.objects.create_user(
            username=f'{role}@example.com', email=f'{role}@example.com', password='not-a-real-password-1',
            role=role, is_approved=True, is_staff=role in ('admin', 'staff'),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')

    def send(self, **changes):
        return self.client.post(PROOFS, {'amount': '300', 'picture': picture(), **changes}, format='multipart')

    def overview(self):
        return self.client.get(f'{LIST}overview/').json()['data']

    def test_a_receipt_waits_to_be_checked(self):
        response = self.send(name=' Ana ', email='ana@example.com')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['data'], {'received': True})
        gift = Donation.objects.get()
        self.assertEqual(
            (gift.name, gift.email, gift.amount, gift.status),
            ('Ana', 'ana@example.com', Decimal('300'), 'TO_CHECK'),
        )

    def test_name_and_email_are_optional(self):
        self.assertEqual(self.send(name='', email='').status_code, 201)
        gift = Donation.objects.get()
        self.assertEqual((gift.name, gift.email), ('Anonymous', None))

    def test_the_date_is_the_day_in_manila(self):
        # 1 January, 7 AM in Manila.
        with mock.patch('django.utils.timezone.now', return_value=datetime(2026, 12, 31, 23, tzinfo=dt_timezone.utc)):
            self.send()
        self.assertEqual(Donation.objects.get().date.isoformat(), '2027-01-01')

    def test_the_picture_is_made_small_and_loses_hidden_details(self):
        exif = Image.Exif()
        exif[0x010E] = 'where it was taken'
        exif[0x0112] = 6  # Turned on its side.
        self.send(picture=picture('JPEG', (4000, 3000), exif=exif))
        kept = bytes(GiftProof.objects.get().picture)
        with Image.open(io.BytesIO(kept)) as opened:
            self.assertEqual((opened.format, opened.size), ('JPEG', (1200, 1600)))
            self.assertFalse(dict(opened.getexif()))
        self.assertNotIn(b'where it was taken', kept)

    def test_every_kind_of_jpeg(self):
        for mode in ('RGB', 'L', 'CMYK'):
            out = io.BytesIO()
            Image.new(mode, (300, 600)).save(out, 'JPEG', progressive=True)
            self.assertEqual(self.send(picture=file(out.getvalue())).status_code, 201, mode)

    def test_a_busy_picture_is_kept_small(self):
        out = io.BytesIO()
        Image.frombytes('RGB', (1200, 1600), os.urandom(1200 * 1600 * 3)).save(out, 'JPEG', quality=75)
        self.assertEqual(self.send(picture=file(out.getvalue())).status_code, 201)
        self.assertLess(len(GiftProof.objects.get().picture), 1_000_000)

    def test_what_is_refused(self):
        gif = io.BytesIO()
        Image.new('P', (10, 10)).save(gif, 'GIF')
        for wrong in (
            {'amount': '0'}, {'amount': '-5'}, {'amount': 'lots'}, {'amount': '1000001'}, {'amount': 'NaN'},
            {'email': 'not an email'}, {'email': 'a' * 250 + '@b.co'}, {'name': 'x' * 101}, {'website': 'http://spam.example'},
            {'picture': file(b'<svg onload="alert(1)"/>')}, {'picture': file(gif.getvalue())},
            {'picture': file(picture().read()[:200])}, {'picture': ''},
            {'picture': file(b'0' * (3 * 1024 * 1024 + 1))}, {'picture': picture('JPEG', (4001, 3000))},
            # Small files that take a lot of memory to open.
            {'picture': picture('PNG')}, {'picture': picture('WEBP')},
        ):
            self.assertEqual(self.send(**wrong).status_code, 400, list(wrong))
        self.assertFalse(Donation.objects.exists())

    def test_the_same_receipt_twice_is_one_gift(self):
        self.assertEqual([self.send().status_code for _ in range(2)], [201, 201])
        self.assertEqual(Donation.objects.count(), 1)

    def test_sending_it_again_corrects_it_or_asks_again(self):
        self.send(amount='3000')
        self.send(amount='300.50', email='ana@example.com')
        gift = Donation.objects.get()
        self.assertEqual((gift.amount, gift.email), (Decimal('300.50'), 'ana@example.com'))
        Donation.objects.update(status='FAILED')
        self.send(amount='300')
        gift.refresh_from_db()
        self.assertEqual((gift.status, gift.amount, gift.email), ('TO_CHECK', Decimal('300'), 'ana@example.com'))
        Donation.objects.update(status='COMPLETED')
        self.send(amount='9000')
        gift.refresh_from_db()
        self.assertEqual((gift.status, gift.amount), ('COMPLETED', Decimal('300')))

    def test_the_admin_sees_gifts_already_counted(self):
        self.send()
        self.as_user('admin')
        gift = Donation.objects.get()
        near = Donation.objects.create(name='Ana', amount=300, status='MANUAL_BANK')
        Donation.objects.create(name='Other amount', amount=301, status='COMPLETED')
        Donation.objects.create(name='Long ago', amount=300, status='COMPLETED', date='2020-01-01')
        Donation.objects.create(name='Not counted', amount=300, status='FAILED')
        counted = self.client.get(f'{LIST}{gift.id}/proof/').json()['data']['counted']
        self.assertEqual([(one['id'], one['name']) for one in counted], [(str(near.id), 'Ana')])

    def test_a_giver_cannot_mark_it_received(self):
        self.send(status='COMPLETED', donation_type='MONTHLY')
        gift = Donation.objects.get()
        self.assertEqual((gift.status, gift.donation_type), ('TO_CHECK', 'ONE_TIME'))

    def test_a_flood_stops(self):
        with mock.patch('apps.donations.proofs.MOST_WAITING', 1):
            self.assertEqual(self.send().status_code, 201)
            self.assertEqual(self.send(picture=picture(colour='red')).status_code, 503)
        codes = [self.send(amount='0').status_code for _ in range(59)]
        self.assertEqual((codes[57], codes[58]), (400, 429))

    def test_it_counts_only_once_it_is_found(self):
        Donation.objects.create(name='By hand', amount=100, status='MANUAL_BANK')
        self.send()
        self.as_user('admin')
        before = self.overview()
        self.assertEqual((before['totalRaised'], before['totalDonors'], before['toCheckCount']), (100, 1, 1))
        gift = self.client.get(f'{LIST}?status=TO_CHECK').json()['data']['results'][0]
        self.assertTrue(gift['has_proof'])
        address = f"{LIST}{gift['id']}/"
        changed = self.client.patch(address, {'status': 'COMPLETED', 'amount': '250'}, format='json')
        self.assertEqual(changed.status_code, 200)
        after = self.overview()
        self.assertEqual((after['totalRaised'], after['totalDonors'], after['toCheckCount']), (350, 2, 0))
        self.client.patch(address, {'status': 'FAILED'}, format='json')
        self.assertEqual(self.overview()['totalRaised'], 100)

    def test_only_super_admins_see_receipts(self):
        self.send()
        address = f'{LIST}{Donation.objects.get().id}/proof/'
        self.assertEqual(self.client.get(address).status_code, 401)
        for role in ('staff', 'carrier'):
            self.as_user(role)
            self.assertEqual(self.client.get(address).status_code, 403, role)
            self.assertEqual(self.client.get(LIST).status_code, 403, role)
        self.as_user('admin')
        response = self.client.get(address)
        self.assertTrue(response.json()['data']['picture'].startswith('data:image/jpeg;base64,'))
        self.assertEqual(response['Cache-Control'], 'no-store')
        by_hand = Donation.objects.create(name='By hand', amount=100)
        self.assertEqual(self.client.get(f'{LIST}{by_hand.id}/proof/').status_code, 404)

    def test_deleting_a_gift_deletes_its_receipt(self):
        self.send()
        self.as_user('admin')
        self.assertEqual(self.client.delete(f'{LIST}{Donation.objects.get().id}/').status_code, 204)
        self.assertFalse(GiftProof.objects.exists())

    def test_a_receipt_goes_after_a_year_and_the_gift_stays(self):
        self.send()
        self.send(picture=picture(colour='red'))
        old = GiftProof.objects.first()
        GiftProof.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=400))
        self.assertEqual(delete_old_data()['receipts'], 1)
        self.assertEqual((GiftProof.objects.count(), Donation.objects.count()), (1, 2))
