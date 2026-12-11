from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from . import two_step
from .throttles import TOO_MANY_TRIES, client_ip, note_failure, too_many_failures


class AdminTwoStepAuthenticationForm(AdminAuthenticationForm):
    """
    Django admin's sign-in, with the same second step as the admin area: the
    6-digit code (or a recovery code) for anyone who has two-step on. When
    ADMIN_TWO_STEP_REQUIRED is True, nobody gets in here without it.
    """
    code = forms.CharField(
        label='Two-step code',
        required=False,
        max_length=32,
        help_text='The 6-digit code from your authenticator app, or a recovery code.',
        widget=forms.TextInput(attrs={'autocomplete': 'one-time-code', 'inputmode': 'numeric'}),
    )

    def clean(self):
        ip = client_ip(self.request) if self.request else ''
        if too_many_failures('admin-login-ip', ip):
            raise ValidationError(TOO_MANY_TRIES, code='too_many_tries')
        try:
            return super().clean()
        except ValidationError as error:
            if getattr(error, 'code', None) in ('invalid_login', 'two_step_code'):
                note_failure('admin-login-ip', ip)
            raise

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if two_step.has_two_step(user):
            code = self.cleaned_data.get('code')
            if not code:
                raise ValidationError(
                    'Enter the 6-digit code from your authenticator app, or a recovery code.',
                    code='two_step_needed',
                )
            try:
                method = two_step.verify(user, code)
            except two_step.TwoStepLocked:
                raise ValidationError(TOO_MANY_TRIES, code='too_many_tries')
            if not method:
                raise ValidationError(
                    'Enter the current 6-digit code from your authenticator app, or a recovery code.',
                    code='two_step_code',
                )
        elif two_step.is_required():
            raise ValidationError(
                'Two-step sign-in is required. Turn it on from the HopeBegins admin '
                'area first, then sign in here with your code.',
                code='two_step_setup',
            )
