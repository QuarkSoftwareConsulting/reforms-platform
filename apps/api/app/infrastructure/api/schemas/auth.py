from pydantic import BaseModel, Field


class PasswordResetIn(BaseModel):
    email: str = Field(max_length=254)
    locale: str = Field(default="es", max_length=10)


class EmailVerificationIn(BaseModel):
    locale: str = Field(default="es", max_length=10)
