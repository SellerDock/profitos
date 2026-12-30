from pydantic import BaseModel, Field, SecretStr, model_validator

from app.schemas.account import AccountRead
from app.schemas.strict import StrictMutationModel

_Color = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class EmpikConnect(StrictMutationModel):
    api_key: SecretStr = Field(min_length=1, max_length=512)
    name: str | None = Field(default=None, max_length=255)
    color: str | None = _Color
    account_id: int | None = None


class ShopifyConnect(StrictMutationModel):
    shop: str = Field(min_length=1, max_length=255)
    access_token: SecretStr | None = Field(default=None, max_length=512)
    client_id: str | None = Field(default=None, max_length=255)
    client_secret: SecretStr | None = Field(default=None, max_length=512)
    name: str | None = Field(default=None, max_length=255)
    color: str | None = _Color
    account_id: int | None = None

    @model_validator(mode="after")
    def exactly_one_credential_mode(self):
        token = bool(self.access_token and self.access_token.get_secret_value().strip())
        client_id = bool(self.client_id and self.client_id.strip())
        secret = bool(self.client_secret and self.client_secret.get_secret_value().strip())
        complete = client_id and secret and not token
        token_only = token and not client_id and not secret
        if not (complete or token_only):
            raise ValueError("Podaj token dostępu albo parę Client ID i Client Secret.")
        return self


class ChannelConnectResult(BaseModel):
    account: AccountRead
    currency: str
    warnings: list[str]
