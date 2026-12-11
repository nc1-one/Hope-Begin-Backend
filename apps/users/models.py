from django.contrib.auth.models import AbstractUser
from django.db import models
import uuid

class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ROLE_CHOICES = (
        ('admin', 'Super admin'),
        ('staff', 'Admin, no financials'),
        ('carrier', 'Carrier'),
        ('user', 'User'),
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='user')
    email = models.EmailField(unique=True)
    is_approved = models.BooleanField(default=False)

    # Carrier specific fields
    phone = models.CharField(max_length=20, null=True, blank=True)
    church_community = models.CharField(max_length=255, null=True, blank=True)
    carrier_reason = models.TextField(null=True, blank=True)
    agreed_to_guidelines = models.BooleanField(default=False)

    # Use email as the username field
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    def __str__(self):
        return self.email


class TwoStepDevice(models.Model):
    """
    One admin's authenticator app. The secret is shown once, at setup, and is
    never sent out again: no API response or admin page includes it.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='two_step')
    secret = models.CharField(max_length=64)
    # Empty until the first code is confirmed; until then two-step is not on.
    confirmed_at = models.DateTimeField(null=True, blank=True)
    # The 30-second step of the last code used, so no code works twice.
    last_used_step = models.BigIntegerField(null=True, blank=True)
    # Wrong codes in the current window. Kept here rather than in the cache
    # so the limit holds across every server process.
    failed_attempts = models.PositiveIntegerField(default=0)
    failed_window_start = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'two-step sign-in'
        verbose_name_plural = 'two-step sign-ins'

    def __str__(self):
        return f'Two-step sign-in for {self.user.email}'

    @property
    def is_on(self):
        return self.confirmed_at is not None


class TwoStepRecoveryCode(models.Model):
    """A one-time recovery code. Only its SHA-256 hash is stored."""
    device = models.ForeignKey(TwoStepDevice, on_delete=models.CASCADE, related_name='recovery_codes')
    code_hash = models.CharField(max_length=64, db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return 'Recovery code (used)' if self.used_at else 'Recovery code'
