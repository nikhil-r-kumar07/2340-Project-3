from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from . import views
from .forms import AdministratorAuthenticationForm, DeveloperAuthenticationForm

urlpatterns = [
    path("", views.index, name="index"),
    path(
        "administrator/login/",
        LoginView.as_view(
            template_name="chat/administrator_login.html",
            authentication_form=AdministratorAuthenticationForm,
            next_page="administrator_dashboard",
        ),
        name="administrator_login",
    ),
    path(
        "administrator/logout/",
        LogoutView.as_view(next_page="index"),
        name="administrator_logout",
    ),
    path("administrator/", views.administrator_dashboard, name="administrator_dashboard"),
    path(
        "developer/login/",
        LoginView.as_view(
            template_name="chat/developer_login.html",
            authentication_form=DeveloperAuthenticationForm,
            next_page="manage_sources",
        ),
        name="developer_login",
    ),
    path(
        "developer/logout/",
        LogoutView.as_view(next_page="index"),
        name="developer_logout",
    ),
    path("sources/", views.manage_sources, name="manage_sources"),
    path("developer/accuracy/", views.accuracy_results, name="accuracy_results"),
    path("api/accuracy/<str:case_id>/", views.run_accuracy_case, name="run_accuracy_case"),
    path("api/ask/", views.ask, name="ask"),
    path("api/reset/", views.reset, name="reset"),
    path("api/display/", views.display, name="display"),
]
