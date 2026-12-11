from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone
from .models import Prayer, PrayerResponse
from apps.users.tasks import (
    send_prayer_encouragement_email,
    send_prayer_received_email,
    send_urgent_prayer_alert,
)
from apps.action_plans.emails import ECOACH_APP_URL, ECOACH_WEB_URL
from common.crisis import mentions_crisis
from common.email_copy import ECOACH_LANGUAGES, LANGUAGES, copy_for, site_path
from common.email_parts import crisis_text
from common.utils import get_site_url
import logging

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Prayer)
def flag_urgent_request(sender, instance, raw=False, **kwargs):
    # Once, when the request arrives: words about suicide or self-harm in the
    # name or the request mark it urgent, so the team sees it first.
    if raw or not instance._state.adding:
        return
    if mentions_crisis(instance.title, instance.content):
        instance.is_urgent = True


@receiver(post_save, sender=Prayer)
def answer_new_request(sender, instance, created, raw=False, **kwargs):
    """
    The moment a request arrives: an email to the requester, in their
    language, that it came and a Hope Carrier will pray within the hours we
    promise (settings.PRAYER_PROMISE_HOURS), with their country's crisis
    line; and if it is urgent, an alert to the admin team.
    """
    if not created or raw:
        return
    lang = instance.lang if instance.lang in LANGUAGES else 'en'
    c = copy_for(lang).PRAYER
    # The title field holds the requester's first name.
    name = '' if instance.is_anonymous else (instance.title or '').strip()
    greeting = c['greeting'].format(name=name) if name else c['greeting_no_name']
    # The request itself is not quoted, as in the email after they are prayed for.
    message = (
        f"{greeting}\n\n{c['received'].format(hours=settings.PRAYER_PROMISE_HOURS)}\n\n"
        f"{crisis_text(lang, instance.country)}\n\n"
        f"{c['sign_off']}"
    )
    email, subject, urgent = instance.email, c['received_subject'], instance.is_urgent
    country, created_at = instance.country, instance.created_at.isoformat()

    def queue():
        # Once the request is saved for good. If the queue is down the
        # request is still saved, so log it and let the person carry on.
        if urgent:
            try:
                send_urgent_prayer_alert.delay(lang, country, created_at)
            except Exception:
                logger.exception(f"Could not queue the urgent alert for prayer {instance.id}")
        try:
            send_prayer_received_email.delay(email, subject, message, lang)
        except Exception:
            logger.exception(f"Could not queue the received email for prayer {instance.id}")

    transaction.on_commit(queue)


@receiver(pre_save, sender=Prayer)
def capture_old_status(sender, instance, **kwargs):
    try:
        old_instance = Prayer.objects.get(pk=instance.pk)
        instance._old_status = old_instance.status
        instance._old_assigned_to_id = old_instance.assigned_to_id
    except Prayer.DoesNotExist:
        instance._old_status = None
        instance._old_assigned_to_id = None


@receiver(pre_save, sender=Prayer)
def stamp_progress(sender, instance, raw=False, **kwargs):
    """
    When the request was given to its carrier, when they started praying and
    when it was prayed for, however the change was made: the team's Assign
    button, the carrier's buttons or an edit in the admin panel.
    """
    if raw:
        return
    now = timezone.now()
    old_status = getattr(instance, '_old_status', None)
    if instance.assigned_to_id != getattr(instance, '_old_assigned_to_id', None):
        # A new carrier, or none: their own clock and their own reminder.
        instance.assigned_at = now if instance.assigned_to_id else None
        instance.started_at = None
        instance.carrier_reminded_at = None
    if instance.status in ('NEW', 'ASSIGNED'):
        instance.started_at = None
    elif instance.status == 'ON_PROGRESS' and old_status != 'ON_PROGRESS':
        instance.started_at = now
    if instance.status != 'COMPLETED':
        instance.completed_at = None
    elif old_status != 'COMPLETED':
        instance.completed_at = now

@receiver(post_save, sender=Prayer)
def send_prayer_notification(sender, instance, created, **kwargs):
    # Check if status changed to COMPLETED
    old_status = getattr(instance, '_old_status', None)
    
    if instance.status == 'COMPLETED' and old_status != 'COMPLETED':
        logger.info(f"Prayer {instance.id} marked as COMPLETED. Sending notification email.")
        
        # 1. Prepare the email in the language of the page they asked from.
        # The title field holds the requester's name.
        lang = instance.lang
        c = copy_for(lang).PRAYER
        name = (instance.title or '').strip()
        greeting = c['greeting'].format(name=name) if name else c['greeting_no_name']
        subject = c['subject']
        # The request itself is not quoted: email previews can be seen by
        # others, and the person already knows what they asked.
        message = f"{greeting}\n\n{c['prayed']}\n\n"

        # 2. The carrier's note, only if they ticked "Send me a short note of
        # encouragement after" on the form. Everyone gets this email, with
        # their crisis line; the note is the part the box asked for.
        latest_response = None
        if instance.wants_follow_up:
            latest_response = (
                PrayerResponse.objects.filter(prayer=instance).order_by('-created_at').first()
            )
        if latest_response:
            message += (
                f"{c['note']}\n"
                f"--------------------------------------------------\n"
                f"\"{latest_response.content}\"\n"
                f"--------------------------------------------------\n\n"
            )

        # Someone to talk to: the e-coach speaks English and Filipino; other
        # languages get their country's free lines.
        if lang in ECOACH_LANGUAGES:
            someone = f"{c['ecoach']} {ECOACH_APP_URL}\n{c['ecoach_computer']} {ECOACH_WEB_URL}"
        else:
            someone = f"{c['help']} {get_site_url(site_path(lang, '/help'))}"
        message += (
            f"{c['praying_with_you']} {someone}\n\n"
            f"{crisis_text(lang, instance.country)}\n\n"
            f"{c['sign_off']}"
        )

        # 3. Send email asynchronously using Celery
        send_prayer_encouragement_email.delay(instance.email, subject, message, lang)
