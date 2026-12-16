# -*- coding: utf-8 -*-
"""Versioned standard v1 canonical item definitions (seed for ``dict.db``).

The live authority is the global dictionary table ``canonical_item``.  This
module is the reviewable, versioned seed used by the dictionary migration and
tests; extraction reads the table, never this module.

Every active extraction rule's ``canonical_id`` must have a definition here.
Numeric rules require ``unit_si`` and ``decimals``; enum rules require an
``enum_id`` that exists in ``enum_set``.  Definitions that are not backed by an
active rule are rejected by the extract configuration check.
"""
from __future__ import annotations

from typing import Any

STANDARD_VERSION = "v1"
UPDATED_AT = "2026-12-16T00:00:00+08:00"
SOURCE_STANDARD = "standard-v1-dictionary.md"
SOURCE_ALIGNED = "standard-v1-extract-rules.md; standard-v1-dictionary.md; 360ID.py"

# canonical_id -> (standard_name, unit_si, decimals, enum_id, cluster, source)
_ITEMS: dict[str, tuple[str, str | None, int | None, str | None, str, str]] = {
    # demographics
    "cln.age": ("Age", "years", 0, None, "demog", SOURCE_STANDARD),
    "cln.sex": ("Sex", None, None, "sex", "demog", SOURCE_STANDARD),
    "cln.sbp": ("SBP", "mmHg", 0, None, "demog", SOURCE_STANDARD),
    "cln.dbp": ("DBP", "mmHg", 0, None, "demog", SOURCE_STANDARD),
    # clinical text / history
    "cln.diagnosis": ("Diagnosis", None, None, None, "history", SOURCE_STANDARD),
    "pth.dx": ("Path_Dx", None, None, None, "path", SOURCE_STANDARD),
    "pth.histology": ("Path_Histology", None, None, None, "path", SOURCE_STANDARD),
    "cln.past_history": ("Past_History", None, None, None, "history", SOURCE_ALIGNED),
    "cln.personal_history": ("Personal_History", None, None, None, "history", SOURCE_ALIGNED),
    "cln.blood_viscosity": ("Blood_Viscosity", None, None, None, "lab_biochem", SOURCE_ALIGNED),
    "cln.fecal_routine": ("Fecal_Routine", None, None, None, "lab_biochem", SOURCE_ALIGNED),
    # history binaries
    "cln.smoking": ("Smoking", None, None, "smoking", "history", SOURCE_STANDARD),
    "cln.hypertension": ("Hypertension", None, None, "binary", "history", SOURCE_STANDARD),
    "cln.diabetes": ("Diabetes", None, None, "binary", "history", SOURCE_STANDARD),
    "cln.family_history": ("Family_History", None, None, "binary", "history", SOURCE_STANDARD),
    "cln.critical_illness": ("Critical_Illness", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.resuscitation": ("Resuscitation", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.death": ("Death", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.auto_discharge": ("Auto_Discharge", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.copd": ("COPD", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.respiratory_failure": ("Respiratory_Failure", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.pulmonary_hypertension": ("Pulmonary_Hypertension", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.atherosclerosis": ("Atherosclerosis", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.ckd": ("CKD", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.renal_failure": ("Renal_Failure", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.hepatorenal_syndrome": ("Hepatorenal_Syndrome", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.splenomegaly": ("Splenomegaly", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.splenic_infarction": ("Splenic_Infarction", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.post_splenectomy": ("Post_Splenectomy", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.hepatic_encephalopathy": ("Hepatic_Encephalopathy", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.cognitive_impairment": ("Cognitive_Impairment", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.anxiety": ("Anxiety", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.epilepsy": ("Epilepsy", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.parkinson": ("Parkinson", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.schizophrenia": ("Schizophrenia", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.gi_bleeding": ("GI_Bleeding", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.ascites": ("Ascites", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.hyperlipidemia": ("Hyperlipidemia", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.cirrhosis": ("Cirrhosis", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.intestinal_polyp": ("Intestinal_Polyp", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.intestinal_obstruction": ("Intestinal_Obstruction", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.colorectal_cancer": ("Colorectal_Cancer", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.malignancy": ("Malignancy", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.cholecystitis": ("Cholecystitis", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.cholangitis": ("Cholangitis", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.anemia": ("Anemia", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.appendicitis": ("Appendicitis", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.ulcer": ("Ulcer", None, None, "binary", "history", SOURCE_ALIGNED),
    "cln.urinary_infection": ("Urinary_Infection", None, None, "binary", "history", SOURCE_ALIGNED),
    # haematology
    "lab.wbc": ("WBC", "10^9/L", 2, None, "lab_heme", SOURCE_STANDARD),
    "lab.rbc": ("RBC", "10^12/L", 2, None, "lab_heme", SOURCE_STANDARD),
    "lab.hgb": ("Hb", "g/L", 0, None, "lab_heme", SOURCE_STANDARD),
    "lab.hct": ("HCT", "L/L", 2, None, "lab_heme", SOURCE_STANDARD),
    "lab.plt": ("PLT", "10^9/L", 0, None, "lab_heme", SOURCE_STANDARD),
    "lab.neutrophil": ("NEUT", "10^9/L", 2, None, "lab_heme", SOURCE_STANDARD),
    "lab.lymphocyte": ("LYMPH", "10^9/L", 2, None, "lab_heme", SOURCE_STANDARD),
    # coagulation
    "lab.pt": ("PT", "s", 1, None, "lab_coag", SOURCE_STANDARD),
    "lab.aptt": ("APTT", "s", 1, None, "lab_coag", SOURCE_STANDARD),
    "lab.inr": ("INR", "ratio", 2, None, "lab_coag", SOURCE_STANDARD),
    "lab.fibrinogen": ("FIB", "g/L", 2, None, "lab_coag", SOURCE_STANDARD),
    "lab.ddimer": ("D_Dimer", "mg/L FEU", 2, None, "lab_coag", SOURCE_STANDARD),
    # biochemistry
    "lab.alt": ("ALT", "U/L", 0, None, "lab_biochem", SOURCE_STANDARD),
    "lab.ast": ("AST", "U/L", 0, None, "lab_biochem", SOURCE_STANDARD),
    "lab.alp": ("ALP", "U/L", 0, None, "lab_biochem", SOURCE_STANDARD),
    "lab.ggt": ("GGT", "U/L", 0, None, "lab_biochem", SOURCE_STANDARD),
    "lab.tbil": ("TBil", "umol/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.dbil": ("DBil", "umol/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.tp": ("TP", "g/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.alb": ("ALB", "g/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.creatinine": ("Cr", "umol/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.urea": ("Urea", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.bun": ("BUN", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.ua": ("UA", "umol/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.glucose": ("GLU", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.hba1c": ("HbA1c", "%", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.tc": ("TC", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.tg": ("TG", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.hdl_c": ("HDL-C", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.ldl_c": ("LDL-C", "mmol/L", 2, None, "lab_biochem", SOURCE_STANDARD),
    "lab.crp": ("CRP", "mg/L", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.egfr": ("eGFR", "mL/min/1.73m2", 1, None, "lab_biochem", SOURCE_STANDARD),
    "lab.ammonia": ("Ammonia", "umol/L", 1, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.tba": ("TBA", "umol/L", 1, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.lactate": ("Lactate", "mmol/L", 1, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.insulin": ("Insulin", "pmol/L", 2, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.ferritin": ("Ferritin", "ng/mL", 1, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.hbsag": ("HBsAg", "IU/mL", 2, "binary", "lab_biochem", SOURCE_ALIGNED),
    "lab.po2": ("PaO2", "kPa", 2, None, "lab_biochem", SOURCE_ALIGNED),
    "lab.pco2": ("PaCO2", "kPa", 2, None, "lab_biochem", SOURCE_ALIGNED),
    # tumour markers
    "lab.afp": ("AFP", "ng/mL", 2, None, "lab_tumor", SOURCE_STANDARD),
    "lab.cea": ("CEA", "ng/mL", 2, None, "lab_tumor", SOURCE_STANDARD),
    "lab.ca125": ("CA125", "U/mL", 1, None, "lab_tumor", SOURCE_STANDARD),
    "lab.ca153": ("CA153", "U/mL", 1, None, "lab_tumor", SOURCE_STANDARD),
    "lab.ca199": ("CA199", "U/mL", 1, None, "lab_tumor", SOURCE_STANDARD),
    "lab.ca724": ("CA724", "U/mL", 1, None, "lab_tumor", SOURCE_STANDARD),
    "lab.he4": ("HE4", "pmol/L", 1, None, "lab_tumor", SOURCE_STANDARD),
}

#: Column order of the ``canonical_item`` table / seed rows.
COLUMNS = (
    "canonical_id",
    "standard_name",
    "unit_si",
    "decimals",
    "enum_id",
    "cluster",
    "status",
    "source",
    "standard_version",
    "description",
    "updated_at",
)


def item_rows() -> list[tuple[Any, ...]]:
    """Return deterministic ``canonical_item`` rows (insert order by id)."""
    rows: list[tuple[Any, ...]] = []
    for cid in sorted(_ITEMS):
        name, unit, decimals, enum_id, cluster, source = _ITEMS[cid]
        rows.append(
            (
                cid,
                name,
                unit,
                decimals,
                enum_id,
                cluster,
                "active",
                source,
                STANDARD_VERSION,
                None,
                UPDATED_AT,
            )
        )
    return rows


def as_dicts() -> list[dict[str, Any]]:
    return [dict(zip(COLUMNS, row)) for row in item_rows()]


#: canonical_id -> row dict (convenience for tests / migration checks).
CANONICAL_ITEMS: dict[str, dict[str, Any]] = {
    row["canonical_id"]: row for row in as_dicts()
}
