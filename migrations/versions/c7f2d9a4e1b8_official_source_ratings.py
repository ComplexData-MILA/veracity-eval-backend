"""Official sources rated 1.0 in domains, as in domain_pc1.csv (docs/verdict-scoring.md)

Revision ID: c7f2d9a4e1b8
Revises: b4e8c1a6d2f7
Create Date: 2026-11-26 12:00:00.000000

"""

from typing import Sequence, Union

import uuid

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7f2d9a4e1b8"
down_revision: Union[str, None] = "b4e8c1a6d2f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DESCRIPTION = "Official government or intergovernmental source"
# Official domains with an earlier domain_pc1.csv rating, restored on downgrade
PREVIOUS = {
    "cdc.gov": 0.964445730133301,
    "congress.gov": 0.910055955606308,
    "fda.gov": 0.590162279584314,
    "ipcc.ch": 0.75392039920783,
    "nasa.gov": 0.956315766887341,
    "nhs.uk": 0.552065475980663,
    "nih.gov": 0.886771469465883,
    "noaa.gov": 0.909650346870873,
    "unicef.org": 0.552065475980663,
    "who.int": 0.822010458547328,
}
# Official domains new to domain_pc1.csv. They may already be in domains, unrated, from earlier searches.
ADDED = [
    "abs.gov.au",
    "alberta.ca",
    "assembly.ab.ca",
    "assnat.qc.ca",
    "bac-lac.gc.ca",
    "bankofcanada.ca",
    "bccdc.ca",
    "bls.gov",
    "canada.ca",
    "cbsa-asfc.gc.ca",
    "census.gov",
    "cihr-irsc.gc.ca",
    "cmhc-schl.gc.ca",
    "ec.gc.ca",
    "elections.ca",
    "electionsquebec.qc.ca",
    "epa.gov",
    "europa.eu",
    "forces.gc.ca",
    "gazette.gc.ca",
    "gnb.ca",
    "gouv.qc.ca",
    "gouvernement.fr",
    "gov.bc.ca",
    "gov.mb.ca",
    "gov.nl.ca",
    "gov.nt.ca",
    "gov.nu.ca",
    "gov.pe.ca",
    "gov.sk.ca",
    "gov.uk",
    "gov.yk.ca",
    "hc-sc.gc.ca",
    "hhs.gov",
    "ic.gc.ca",
    "imf.org",
    "insee.fr",
    "inspq.qc.ca",
    "international.gc.ca",
    "justice.gc.ca",
    "leg.bc.ca",
    "legifrance.gouv.fr",
    "novascotia.ca",
    "oag-bvg.gc.ca",
    "oecd.org",
    "ola.org",
    "ons.gov.uk",
    "ontario.ca",
    "ourcommons.ca",
    "parl.ca",
    "parliament.uk",
    "pbo-dpb.ca",
    "phac-aspc.gc.ca",
    "pm.gc.ca",
    "princeedwardisland.ca",
    "publichealthontario.ca",
    "quebec.ca",
    "rcmp-grc.gc.ca",
    "revenuquebec.ca",
    "saskatchewan.ca",
    "scc-csc.ca",
    "sencanada.ca",
    "service-public.fr",
    "statcan.gc.ca",
    "un.org",
    "unesco.org",
    "usa.gov",
    "weather.gc.ca",
    "worldbank.org",
    "wto.org",
    "yukon.ca",
]

UPSERT = sa.text(
    """
    INSERT INTO domains (id, domain_name, credibility_score, is_reliable, description, created_at, updated_at)
    VALUES (:id, :domain, 1.0, TRUE, :description, NOW(), NOW())
    ON CONFLICT (domain_name) DO UPDATE SET
        credibility_score = 1.0, is_reliable = TRUE, description = :description, updated_at = NOW()
    """
)


def upgrade():
    for domain in sorted(PREVIOUS) + ADDED:
        op.get_bind().execute(UPSERT, {"id": uuid.uuid4(), "domain": domain, "description": DESCRIPTION})


def downgrade():
    restore = sa.text(
        "UPDATE domains SET credibility_score = :score, description = NULL, updated_at = NOW() WHERE domain_name = :domain"
    )
    for domain, score in PREVIOUS.items():
        op.get_bind().execute(restore, {"domain": domain, "score": score})
    # Sources point at these rows, so they are made unrated again rather than deleted
    for domain in ADDED:
        op.get_bind().execute(restore, {"domain": domain, "score": None})
