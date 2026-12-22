from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class AuthorityEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    family: str = Field(min_length=1)
    document: str = Field(min_length=1)
    revision: int = Field(ge=1)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")
    starts: AwareDatetime
    ends: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_window(self):
        if self.ends and self.ends <= self.starts:
            raise ValueError("Empty authority interval")
        return self
