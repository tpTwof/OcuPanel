"""账号资料及改密的 HTTP 回归。"""

from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image

from test_chat_routes import ApiTestCase

from core import db
import database


class AccountSettingsTests(ApiTestCase):
    def bearer(self, account: dict) -> dict:
        return {"Authorization": f"Bearer {account['token']}"}

    def login(self, username: str, password: str):
        return self.client.post("/api/account/login", json={"username": username, "password": password})

    def test_profile_is_private_and_supports_removing_avatar(self) -> None:
        owner = self.account("account-owner")
        other = self.account("account-other")
        owner_headers = self.bearer(owner)
        other_headers = self.bearer(other)
        image = BytesIO()
        Image.new("RGB", (320, 160), "blue").save(image, format="PNG")
        avatar = base64.b64encode(image.getvalue()).decode("ascii")
        changes = {"display_name": "  小明  ", "avatar": avatar}

        self.assertEqual(self.client.patch("/api/account/me", json=changes).status_code, 401)
        self.assertEqual(self.client.patch(
            "/api/account/me", headers=other_headers, json={"user_id": owner["user"]["id"], **changes},
        ).status_code, 422)
        response = self.client.patch("/api/account/me", headers=owner_headers, json=changes)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        profile = response.json()["user"]
        self.assertEqual(profile["display_name"], "小明")
        media_type, encoded = profile["avatar"].split(",", 1)
        self.assertEqual(media_type, "data:image/webp;base64")
        with Image.open(BytesIO(base64.b64decode(encoded))) as stored:
            self.assertEqual((stored.format, stored.size), ("WEBP", (256, 128)))
        self.assertEqual(self.client.get("/api/account/me", headers=owner_headers).json()["user"], profile)
        self.assertIsNone(self.client.get("/api/account/me", headers=other_headers).json()["user"]["avatar"])

        invalid = self.client.patch("/api/account/me", headers=owner_headers, json={"avatar": "bm90LWltYWdl"})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.get("/api/account/me", headers=owner_headers).json()["user"], profile)
        removed = self.client.patch("/api/account/me", headers=owner_headers, json={"avatar": None})
        self.assertIsNone(removed.json()["user"]["avatar"])
        self.assertEqual(removed.json()["user"]["display_name"], "小明")
        reset = self.client.patch("/api/account/me", headers=owner_headers, json={"display_name": " "})
        self.assertEqual(reset.json()["user"]["display_name"], "account-owner")

    def test_change_password_keeps_current_token_and_revokes_other_tokens(self) -> None:
        owner = self.account("password-owner")
        second_login = self.login("password-owner", "secret123").json()
        other = self.account("password-other")
        owner_headers = self.bearer(owner)
        payload = {"current_password": "secret123", "new_password": "updated-secret123"}
        self.assertEqual(self.client.post("/api/account/password", json=payload).status_code, 401)
        invalid = self.client.post("/api/account/password", headers=owner_headers, json={
            **payload, "current_password": "wrong-password",
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.get("/api/account/me", headers=self.bearer(second_login)).status_code, 200)
        response = self.client.post("/api/account/password", headers=owner_headers, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get("/api/account/me", headers=owner_headers).status_code, 200)
        self.assertEqual(self.client.get("/api/account/me", headers=self.bearer(second_login)).status_code, 401)
        self.assertEqual(self.client.get("/api/account/me", headers=self.bearer(other)).status_code, 200)
        self.assertEqual(self.login("password-owner", "secret123").status_code, 401)
        self.assertEqual(self.login("password-owner", "updated-secret123").status_code, 200)

    def test_existing_account_survives_avatar_column_migration(self) -> None:
        owner = self.account("old-account")
        with db.connect() as conn:
            conn.execute("ALTER TABLE users DROP COLUMN avatar")
        database.init_db()
        profile = self.client.get("/api/account/me", headers=self.bearer(owner)).json()["user"]
        self.assertEqual(profile["id"], owner["user"]["id"])
        self.assertIsNone(profile["avatar"])
        self.assertEqual(self.login("old-account", "secret123").status_code, 200)
