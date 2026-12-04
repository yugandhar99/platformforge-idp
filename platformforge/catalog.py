from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
Slug = Annotated[str, StringConstraints(min_length=1, max_length=63, pattern=SLUG_PATTERN)]


class Service(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    slug: Slug
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    owner: Slug
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    lifecycle: Literal["experimental", "active", "deprecated"]


def load_catalog(path: Path) -> dict[str, Service]:
    services = TypeAdapter(list[Service]).validate_json(path.read_bytes())
    catalog = {service.slug: service for service in services}
    if len(catalog) != len(services):
        raise ValueError("Catalog contains duplicate service slugs")
    return dict(sorted(catalog.items()))
