import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

User = get_user_model()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.mark.django_db
def test_register_login_me_and_logout_flow(api_client):
    register_url = reverse("auth-register")
    reg_resp = api_client.post(
        register_url,
        data={
            "username": "new_dev",
            "email": "new_dev@example.com",
            "password": "strong-password-123",
        },
        format="json",
    )
    assert reg_resp.status_code == status.HTTP_201_CREATED
    token_key = reg_resp.data["token"]
    assert token_key
    assert reg_resp.data["user"]["username"] == "new_dev"

    # Reject invalid login credentials
    login_url = reverse("auth-login")
    bad_login = api_client.post(
        login_url,
        data={"username": "new_dev", "password": "wrong-password"},
        format="json",
    )
    assert bad_login.status_code == status.HTTP_400_BAD_REQUEST

    # Authenticate with token and check /api/auth/me/
    me_url = reverse("auth-me")
    api_client.credentials(HTTP_AUTHORIZATION=f"Token {token_key}")
    me_resp = api_client.get(me_url)
    assert me_resp.status_code == status.HTTP_200_OK
    assert me_resp.data["username"] == "new_dev"

    # Logout revokes token
    logout_url = reverse("auth-logout")
    logout_resp = api_client.post(logout_url)
    assert logout_resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Token.objects.filter(key=token_key).exists()
