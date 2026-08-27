"""The contract with the upstream publisher.

Upstream owns the shape of ``new_guidelines.json`` and changes it without telling us.
This module is the only place that shape is written down, and ``to_api_payload`` is the
only place upstream field names are connected to ours, so a rename fails here on row one
instead of travelling on to the API as a data problem.
"""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

CODE_RE = r"^\d{5}-\d{4}-\d{2}$"


class UpstreamGuideline(BaseModel):
    """Exactly what the publisher sends us. Anything else is a contract break."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    codes: str = Field(min_length=1)
    content: str = Field(min_length=1)

    @field_validator("codes")
    @classmethod
    def every_code_is_well_formed(cls, v: str) -> str:
        for code in v.split(","):
            if not re.fullmatch(CODE_RE, code.strip()):
                raise ValueError(f"malformed drug code: {code!r}")
        return v

    def to_api_payload(self) -> dict:
        return {
            "name": self.name,
            "procedure_codes": self.codes,
            "content": self.content,
        }
