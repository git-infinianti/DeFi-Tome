from django.contrib import admin
from .models import EmailVerification, EvrmoreAuthenticationAddress
from .sign_in_limit import LimitedAdminAuthenticationForm

admin.site.login_form = LimitedAdminAuthenticationForm

# Register your models here.
admin.site.register(EmailVerification)
admin.site.register(EvrmoreAuthenticationAddress)