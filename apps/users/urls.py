from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from .views import (
    AdminRegistrationView, 
    AdminTeamMemberView,
    AdminTeamView,
    MyTokenObtainPairView, 
    RegistrationView,
    UserViewSet,
    ForgotPasswordView,
    ResetPasswordView,
    LogoutView,
    CarrierApplicationView,
    TwoStepConfirmView,
    TwoStepDisableView,
    TwoStepLoginView,
    TwoStepSetupView,
    TwoStepStatusView,
)

router = DefaultRouter()
router.register(r'', UserViewSet, basename='user')

urlpatterns = [
    path('register/', RegistrationView.as_view(), name='registration'),
    path('register/carrier/', CarrierApplicationView.as_view(), name='carrier_application'),
    path('register/admin/', AdminRegistrationView.as_view(), name='admin_registration'),
    path('login/', MyTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('login/two-step/', TwoStepLoginView.as_view(), name='two_step_login'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('forgot-password/', ForgotPasswordView.as_view(), name='forgot_password'),
    path('reset-password/', ResetPasswordView.as_view(), name='reset_password'),
    # Before the router, so 'two-step' and 'admins' aren't read as user ids.
    path('two-step/', TwoStepStatusView.as_view(), name='two_step_status'),
    path('two-step/setup/', TwoStepSetupView.as_view(), name='two_step_setup'),
    path('two-step/confirm/', TwoStepConfirmView.as_view(), name='two_step_confirm'),
    path('two-step/disable/', TwoStepDisableView.as_view(), name='two_step_disable'),
    path('admins/', AdminTeamView.as_view(), name='admin_team'),
    path('admins/<uuid:pk>/resend/', AdminTeamMemberView.as_view(), {'task': 'resend'}, name='admin_team_resend'),
    path('admins/<uuid:pk>/remove/', AdminTeamMemberView.as_view(), {'task': 'remove'}, name='admin_team_remove'),
    path('', include(router.urls)),
]
