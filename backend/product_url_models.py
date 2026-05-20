from pydantic import BaseModel


class ProductUrlRequest(BaseModel):
    platform: str
    url: str
