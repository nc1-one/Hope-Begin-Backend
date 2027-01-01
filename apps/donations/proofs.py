"""
Receipts that givers upload after sending a gift to a founder's GCash.

Anyone can send one, so nothing here is trusted: the picture is opened and
saved again as a small JPEG, which also drops hidden details such as where a
photo was taken, and the gift waits as TO_CHECK until the team finds it in
GCash.
"""
import hashlib
import io
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone
from PIL import Image, ImageOps
from rest_framework import permissions, serializers, status, views
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apps.users.throttles import client_ip

from .models import Donation, GiftProof

# The site sends a JPEG of at most 1600 pixels a side and under 1 MB
# (src/lib/receiptPicture.ts there), so nothing else has to be opened here:
# a tiny file can hold a picture that takes a gigabyte to unpack.
LARGEST_UPLOAD = 3 * 1024 * 1024
MOST_PIXELS = 12_000_000
# Wide enough to read the small print on a receipt.
LONGEST_SIDE = 1600
# What we'd like to keep at most, in bytes.
KEPT_SIZE = 400_000
# Stops a flood from filling the database. Real gifts get checked long before.
MOST_WAITING = 1000


def small_jpeg(upload):
    """The picture as JPEG bytes. Raises ValueError when it isn't one."""
    try:
        picture = Image.open(upload, formats=('JPEG',))
        if picture.width * picture.height > MOST_PIXELS:
            raise ValueError('too many pixels')
        picture.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
        picture = ImageOps.exif_transpose(picture).convert('RGB')
    except Exception as exc:
        raise ValueError('not a picture we can read') from exc
    # A new picture, so nothing hidden in the old file comes along.
    clean = Image.new('RGB', picture.size)
    clean.paste(picture)
    for quality in (80, 60, 40):
        out = io.BytesIO()
        clean.save(out, 'JPEG', quality=quality, optimize=True)
        if out.tell() <= KEPT_SIZE:
            break
    return out.getvalue()


class GiftProofThrottle(SimpleRateThrottle):
    """Per address, and roomy enough for a church sharing one Wi-Fi."""
    scope = 'gift_proof'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': client_ip(request)}


class GiftProofDayThrottle(GiftProofThrottle):
    """So one address can't fill the waiting list in a day."""
    scope = 'gift_proof_day'


class GiftProofSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=9, decimal_places=2, min_value=Decimal('1'), max_value=Decimal('1000000'),
    )
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True)
    # A FileField, because small_jpeg decides whether it is a picture.
    picture = serializers.FileField()
    website = serializers.CharField(required=False, allow_blank=True)

    def validate_website(self, value):
        if value:
            raise serializers.ValidationError('Anti-spam: Bot detected.')
        return value

    def validate_picture(self, upload):
        if upload.size > LARGEST_UPLOAD:
            raise serializers.ValidationError('That picture is too big. Send one under 3 MB.')
        sent = upload.read()
        upload.seek(0)
        try:
            return {'jpeg': small_jpeg(upload), 'fingerprint': hashlib.sha256(sent).hexdigest()}
        except ValueError:
            raise serializers.ValidationError('Send the receipt as a JPG picture.')


class GiftProofView(views.APIView):
    """Takes a giver's receipt. The answer says nothing about any other gift."""
    authentication_classes = ()
    permission_classes = (permissions.AllowAny,)
    throttle_classes = (GiftProofThrottle, GiftProofDayThrottle)
    parser_classes = (MultiPartParser,)

    def post(self, request):
        form = GiftProofSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        sent = form.validated_data
        fingerprint = sent['picture']['fingerprint']
        received = Response({'received': True}, status=status.HTTP_201_CREATED)

        if self.sent_before(fingerprint, sent):
            return received
        if Donation.objects.filter(status='TO_CHECK').count() >= MOST_WAITING:
            return Response(
                {'detail': "We can't take receipts right now."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        try:
            with transaction.atomic():
                donation = Donation.objects.create(
                    name=sent.get('name') or 'Anonymous',
                    email=sent.get('email') or None,
                    amount=sent['amount'],
                    status='TO_CHECK',
                    # The day it is for the giver; the server keeps UTC.
                    date=timezone.localdate(timezone=ZoneInfo('Asia/Manila')),
                )
                GiftProof.objects.create(
                    donation=donation, picture=sent['picture']['jpeg'], fingerprint=fingerprint,
                )
        except IntegrityError:
            # Both tries arrived at the same moment; one of them was kept.
            if not self.sent_before(fingerprint, sent):
                raise
        return received

    def sent_before(self, fingerprint, sent):
        """
        The same picture again is the same gift: a second try on a slow
        connection, a corrected amount, or a gift marked not received too
        early, which goes back to be checked. A counted gift stays as it is.
        """
        gifts = Donation.objects.filter(proof__fingerprint=fingerprint)
        if not gifts.exists():
            return False
        changes = {'amount': sent['amount'], 'status': 'TO_CHECK', 'updated_at': timezone.now()}
        for field in ('name', 'email'):
            if sent.get(field):
                changes[field] = sent[field]
        gifts.filter(status__in=('TO_CHECK', 'FAILED')).update(**changes)
        return True
