"""Deterministic rule-based auto-tagging for common document types.

No AI/ML models or network calls: each built-in tag uses precompiled
word-boundary regexes over accent-folded OCR text and file names.
"""

import re
import sqlite3
from dataclasses import dataclass
from pathlib import PurePosixPath

from .text import fold

RULES_VERSION = 2
MIN_SCORE = 2
MAX_PAGES = 5
MAX_TEXT = 30_000
CHUNK_SIZE = 500


@dataclass(frozen=True)
class BuiltinTag:
    slug: str
    label_de: str
    label_en: str
    color: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class TagRule:
    slug: str
    label_de: str
    label_en: str
    color: str
    aliases: tuple[str, ...]
    strong: tuple[str, ...]
    medium: tuple[str, ...]
    providers: tuple[str, ...] = ()


EMAIL_PROVIDER_TAGS: dict[str, BuiltinTag] = {
    "gmail": BuiltinTag(
        slug="google-mail",
        label_de="Google Mail",
        label_en="Google Mail",
        color="rose",
        aliases=("gmail",),
    ),
    "icloud": BuiltinTag(
        slug="icloud-mail",
        label_de="iCloud Mail",
        label_en="iCloud Mail",
        color="sky",
        aliases=("icloud", "apple-mail"),
    ),
}


def _compile(terms: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(rf"(?<![^\W_]){re.escape(fold(term))}(?![^\W_])") for term in terms if fold(term)
    )


BUILTIN_RULES: tuple[TagRule, ...] = (
    TagRule(
        slug="rechnung",
        label_de="Rechnung",
        label_en="Invoice",
        color="amber",
        aliases=("invoice", "invoices", "rechnungen", "bill"),
        strong=(
            "rechnungsnummer",
            "rechnungsdatum",
            "rechnung nr",
            "rechnung-nr",
            "rechnungsbetrag",
            "invoice number",
            "tax invoice",
        ),
        medium=(
            "rechnung",
            "invoice",
            "mwst",
            "mehrwertsteuer",
            "umsatzsteuer",
            "ust-idnr",
            "nettobetrag",
            "bruttobetrag",
            "gesamtbetrag",
            "zahlbar bis",
            "fällig am",
            "zahlungsziel",
            "überweisen",
            "vat",
        ),
    ),
    TagRule(
        slug="mahnung",
        label_de="Mahnung",
        label_en="Reminder",
        color="red",
        aliases=("reminder", "overdue", "mahnungen", "inkasso"),
        strong=(
            "mahnung",
            "zahlungserinnerung",
            "mahngebühr",
            "mahngebühren",
            "letzte mahnung",
            "mahnbescheid",
            "vollstreckungsbescheid",
            "inkassobüro",
            "inkassounternehmen",
            "inkassoforderung",
            "inkassoverfahren",
            "payment reminder",
            "final notice",
        ),
        medium=(
            "zahlungsrückstand",
            "offener betrag",
            "verzugszinsen",
            "überfällig",
            "fristsetzung",
            "overdue",
            "past due",
            "debt collection",
            "mahnungstufe",
            "mahnstufe",
        ),
    ),
    TagRule(
        slug="versicherung",
        label_de="Versicherung",
        label_en="Insurance",
        color="blue",
        aliases=("insurance", "versicherungen", "police", "policy"),
        strong=(
            "versicherungsschein",
            "versicherungsbeitrag",
            "beitragsrechnung",
            "schadennummer",
            "schadensmeldung",
            "versicherungsbedingungen",
            "haftpflichtversicherung",
            "hausratversicherung",
            "rechtsschutzversicherung",
            "wohngebäudeversicherung",
            "kfz-versicherung",
            "policy number",
            "insurance certificate",
        ),
        medium=(
            "versicherung",
            "versicherungsnummer",
            "versichert",
            "versicherer",
            "policennummer",
            "selbstbeteiligung",
            "deckungssumme",
            "schadenfall",
            "insurance",
        ),
        providers=(
            "allianz",
            "huk-coburg",
            "huk24",
            "axa",
            "ergo",
            "debeka",
            "generali",
            "zurich",
            "devk",
            "lvm",
            "signal iduna",
            "gothaer",
            "r+v",
        ),
    ),
    TagRule(
        slug="krankenkasse",
        label_de="Krankenkasse",
        label_en="Health Insurance",
        color="teal",
        aliases=("health", "health-insurance", "krankenversicherung", "gkv", "pkv"),
        strong=(
            "krankenversichertennummer",
            "gesundheitskarte",
            "mitgliedsbescheinigung",
            "familienversicherung",
            "zusatzbeitrag",
            "arbeitsunfähigkeitsbescheinigung",
            "krankenkassenbeitrag",
        ),
        medium=(
            "krankenkasse",
            "krankenversicherung",
            "versichertennummer",
            "pflegeversicherung",
            "arbeitsunfähigkeit",
            "krankengeld",
            "gkv",
            "pkv",
            "beihilfe",
            "heilbehandlung",
            "health insurance",
            "versichertenstatus",
        ),
        providers=(
            "aok",
            "die techniker",
            "barmer",
            "dak-gesundheit",
            "ikk",
            "bkk",
            "hek",
            "hkk",
            "kkh",
            "knappschaft",
        ),
    ),
    TagRule(
        slug="behorde",
        label_de="Behörde",
        label_en="Authority",
        color="indigo",
        aliases=("behoerde", "behörden", "behoerden", "authority", "amt"),
        strong=(
            "rechtsbehelfsbelehrung",
            "bußgeldbescheid",
            "gebührenbescheid",
            "bewilligungsbescheid",
            "aufhebungsbescheid",
            "widerspruchsbescheid",
            "steuerbescheid",
            "bürgeramt",
            "einwohnermeldeamt",
            "meldebehörde",
            "bundesmeldegesetz",
            "amtliche meldebescheinigung",
            "meldebestätigung",
            "ordnungsamt",
            "jugendamt",
            "standesamt",
            "arbeitsagentur",
            "jobcenter",
            "bundesamt",
            "landesamt",
            "stadtverwaltung",
            "gemeindeverwaltung",
            "landratsamt",
            "kreisverwaltung",
            "kraftfahrt-bundesamt",
            "rundfunkbeitrag",
            "ausländerbehörde",
        ),
        medium=(
            "bescheid",
            "behörde",
            "aktenzeichen",
            "geschäftszeichen",
            "finanzamt",
            "kommune",
            "verwaltungsvorschrift",
            "vorladung",
            "gez",
            "public authority",
        ),
    ),
    TagRule(
        slug="steuer",
        label_de="Steuer",
        label_en="Tax",
        color="violet",
        aliases=("tax", "steuern", "finanzamt"),
        strong=(
            "steuerbescheid",
            "einkommensteuer",
            "einkommensteuererklärung",
            "steuer-id",
            "steueridentifikationsnummer",
            "lohnsteuerbescheinigung",
            "lohnsteuer",
            "elster",
            "umsatzsteuererklärung",
            "gewerbesteuer",
            "grundsteuerbescheid",
            "kapitalertragsteuer",
            "steuererklärung",
            "spendenbescheinigung",
            "zuwendungsbestätigung",
            "tax return",
            "tax assessment",
        ),
        medium=(
            "finanzamt",
            "steuer",
            "steuern",
            "steuerjahr",
            "veranlagung",
            "vorauszahlung",
            "solidaritätszuschlag",
            "kirchensteuer",
            "freibetrag",
            "abgeltungsteuer",
            "grundsteuer",
            "tax",
            "vat return",
        ),
    ),
    TagRule(
        slug="bank",
        label_de="Bank",
        label_en="Banking",
        color="emerald",
        aliases=("banking", "finanzen", "finance", "konto"),
        strong=(
            "kontoauszug",
            "finanzübersicht",
            "depotauszug",
            "wertpapierabrechnung",
            "kreditkartenabrechnung",
            "rechnungsabschluss",
            "ertragsabrechnung",
            "zinsbescheinigung",
            "freistellungsauftrag",
            "bank statement",
            "account statement",
            "saldenbestätigung",
            "umsatzanzeige",
            "dividendenabrechnung",
            "jahressteuerbescheinigung",
        ),
        medium=(
            "girokonto",
            "tagesgeld",
            "festgeld",
            "depot",
            "depotnummer",
            "wertpapier",
            "dauerauftrag",
            "kontostand",
            "saldo",
            "darlehen",
            "zinsen",
            "etf",
            "aktien",
            "isin",
            "wkn",
            "sparplan",
            "buchungstag",
            "wertstellung",
        ),
        providers=(
            "sparkasse",
            "volksbank",
            "raiffeisenbank",
            "ing-diba",
            "ing deutschland",
            "dkb",
            "commerzbank",
            "deutsche bank",
            "postbank",
            "comdirect",
            "consorsbank",
            "n26",
            "trade republic",
            "scalable",
        ),
    ),
    TagRule(
        slug="vertrag",
        label_de="Vertrag",
        label_en="Contract",
        color="sky",
        aliases=("contract", "verträge", "vertraege", "agreement"),
        strong=(
            "vertragsnummer",
            "vertragsbestätigung",
            "kündigungsbestätigung",
            "kündigungsfrist",
            "mindestvertragslaufzeit",
            "vertragsbedingungen",
            "nutzungsvertrag",
            "dienstleistungsvertrag",
            "kaufvertrag",
            "darlehensvertrag",
            "leasingvertrag",
            "contract agreement",
        ),
        medium=(
            "vertrag",
            "kündigung",
            "laufzeit",
            "verlängerung",
            "vertragspartner",
            "vereinbarung",
            "vollmacht",
            "contract",
            "renewal",
        ),
    ),
    TagRule(
        slug="gehalt",
        label_de="Gehalt",
        label_en="Payroll",
        color="green",
        aliases=("payroll", "payslip", "lohn", "arbeit", "salary"),
        strong=(
            "entgeltabrechnung",
            "gehaltsabrechnung",
            "lohnabrechnung",
            "abrechnung der bruttolohn",
            "brutto-bezüge",
            "netto-verdienst",
            "arbeitsvertrag",
            "arbeitszeugnis",
            "meldebescheinigung zur sozialversicherung",
            "lohnsteuerbescheinigung",
            "gehaltserhöhung",
            "urlaubsantrag",
            "payslip",
            "pay stub",
            "payroll statement",
        ),
        medium=(
            "gehalt",
            "lohn",
            "entgelt",
            "arbeitgeber",
            "arbeitnehmer",
            "personalnummer",
            "steuerklasse",
            "rentenversicherung",
            "arbeitslosenversicherung",
            "sozialversicherung",
            "auszahlungsbetrag",
            "salary",
            "payroll",
            "wages",
        ),
    ),
    TagRule(
        slug="arzt",
        label_de="Arzt",
        label_en="Medical",
        color="rose",
        aliases=("medical", "gesundheit", "doktor", "klinik", "health-record"),
        strong=(
            "arztbrief",
            "befundbericht",
            "entlassungsbrief",
            "laborbefund",
            "privatrezept",
            "kassenrezept",
            "arztrechnung",
            "zahnarztrechnung",
            "impfpass",
            "überweisungsschein",
            "heil- und kostenplan",
            "medical report",
            "lab results",
            "prescription",
        ),
        medium=(
            "arzt",
            "ärztlich",
            "befund",
            "rezept",
            "diagnose",
            "therapie",
            "medikament",
            "labor",
            "klinik",
            "krankenhaus",
            "praxis",
            "patient",
            "patientin",
            "blutbild",
            "impfung",
            "facharzt",
            "zahnarzt",
            "apotheke",
            "goä",
            "goz",
            "medical",
            "doctor",
            "hospital",
            "diagnosis",
        ),
    ),
    TagRule(
        slug="wohnen",
        label_de="Wohnen",
        label_en="Housing",
        color="orange",
        aliases=("housing", "miete", "nebenkosten", "immobilie", "rent"),
        strong=(
            "mietvertrag",
            "nebenkostenabrechnung",
            "betriebskostenabrechnung",
            "heizkostenabrechnung",
            "hausgeldabrechnung",
            "eigentümerversammlung",
            "mietkaution",
            "mieterhöhung",
            "übergabeprotokoll",
            "wohnungsgeberbestätigung",
            "grundbuchauszug",
            "rental agreement",
            "lease agreement",
        ),
        medium=(
            "miete",
            "mieter",
            "vermieter",
            "kaltmiete",
            "warmmiete",
            "nebenkosten",
            "betriebskosten",
            "heizkosten",
            "hausverwaltung",
            "wohnung",
            "immobilie",
            "hausgeld",
            "kaution",
            "grundsteuer",
            "schornsteinfeger",
            "wasserverbrauch",
            "rent",
            "landlord",
            "tenant",
        ),
    ),
    TagRule(
        slug="energie",
        label_de="Energie & Telekom",
        label_en="Utilities",
        color="cyan",
        aliases=("utilities", "strom", "gas", "telekom", "internet", "mobilfunk"),
        strong=(
            "stromrechnung",
            "stromabrechnung",
            "gasrechnung",
            "gasabrechnung",
            "zählerstand",
            "zählernummer",
            "abschlagsplan",
            "marktlokations-id",
            "mobilfunkrechnung",
            "festnetzrechnung",
            "mobilfunkvertrag",
            "dsl-anschluss",
            "glasfaseranschluss",
            "electricity bill",
            "utility bill",
        ),
        medium=(
            "strom",
            "gas",
            "energie",
            "kwh",
            "kilowattstunde",
            "abschlagszahlung",
            "grundpreis",
            "arbeitspreis",
            "netzbetreiber",
            "wasserwerk",
            "fernwärme",
            "dsl",
            "glasfaser",
            "datenvolumen",
            "jahresabrechnung",
        ),
        providers=(
            "telekom",
            "vodafone",
            "telefonica",
            "o2 germany",
            "1&1",
            "vattenfall",
            "e.on",
            "enbw",
            "stadtwerke",
        ),
    ),
    TagRule(
        slug="auto",
        label_de="Auto",
        label_en="Vehicle",
        color="slate",
        aliases=("vehicle", "kfz", "car", "tuv", "tuev"),
        strong=(
            "hauptuntersuchung",
            "abgasuntersuchung",
            "fahrzeugschein",
            "fahrzeugbrief",
            "zulassungsbescheinigung",
            "kfz-steuer",
            "kfz-versicherung",
            "kfz-kennzeichen",
            "werkstattauftrag",
            "inspektionsbericht",
            "unfallbericht",
            "bußgeldbescheid",
            "geschwindigkeitsüberschreitung",
            "vehicle registration",
            "car service",
        ),
        medium=(
            "kfz",
            "tüv",
            "dekra",
            "gtü",
            "werkstatt",
            "autohaus",
            "inspektion",
            "reifenwechsel",
            "zulassung",
            "kennzeichen",
            "fahrgestellnummer",
            "bußgeld",
            "parkschein",
            "fahrzeug",
            "automobil",
            "adac",
            "leasing",
            "vehicle",
        ),
    ),
    TagRule(
        slug="beleg",
        label_de="Beleg & Garantie",
        label_en="Receipt & Warranty",
        color="pink",
        aliases=("receipt", "warranty", "garantie", "quittung", "bon", "bestellung"),
        strong=(
            "kassenbon",
            "bestellbestätigung",
            "auftragsbestätigung",
            "lieferschein",
            "garantieschein",
            "garantiebescheinigung",
            "garantieurkunde",
            "rücksendeschein",
            "order confirmation",
            "delivery note",
            "warranty certificate",
        ),
        medium=(
            "quittung",
            "beleg",
            "garantie",
            "gewährleistung",
            "bestellung",
            "bestellnummer",
            "artikelnummer",
            "seriennummer",
            "kaufdatum",
            "kaufbeleg",
            "rückgabe",
            "umtausch",
            "receipt",
            "warranty",
        ),
        providers=(
            "amazon",
            "paypal",
            "ebay",
            "ikea",
        ),
    ),
)

_RULES_BY_SLUG: dict[str, TagRule] = {rule.slug: rule for rule in BUILTIN_RULES}
_COMPILED_RULES: tuple[
    tuple[
        str,
        tuple[re.Pattern[str], ...],
        tuple[re.Pattern[str], ...],
        tuple[re.Pattern[str], ...],
    ],
    ...,
] = tuple(
    (rule.slug, _compile(rule.strong), _compile(rule.medium), _compile(rule.providers))
    for rule in BUILTIN_RULES
)

_ALIASES: dict[str, str] = {}
for _item in (*BUILTIN_RULES, *EMAIL_PROVIDER_TAGS.values()):
    _ALIASES[fold(_item.slug)] = _item.slug
    _ALIASES[fold(_item.label_de)] = _item.slug
    _ALIASES[fold(_item.label_en)] = _item.slug
    for _alias in _item.aliases:
        _ALIASES[fold(_alias)] = _item.slug


def classify(path: str, pages: list[str]) -> set[str]:
    """Return matching built-in tag slugs for a document path and extracted pages."""
    filename = fold(PurePosixPath(path).stem)
    text = fold("\n".join(pages[:MAX_PAGES])[:MAX_TEXT])
    matched: set[str] = set()
    for slug, strong_patterns, medium_patterns, provider_patterns in _COMPILED_RULES:
        score = 0
        if any(pattern.search(filename) for pattern in strong_patterns):
            score += 2
        if score < MIN_SCORE and any(pattern.search(filename) for pattern in medium_patterns):
            score += 2
        if score < MIN_SCORE and any(pattern.search(filename) for pattern in provider_patterns):
            score += 2
        if score < MIN_SCORE and text:
            for pattern in strong_patterns:
                if pattern.search(text):
                    score += 2
                    if score >= MIN_SCORE:
                        break
        # Provider names add at most +1 in text so multi-bank footers never trigger alone.
        if score < MIN_SCORE and text and any(p.search(text) for p in provider_patterns):
            score += 1
        if score < MIN_SCORE and text:
            for pattern in medium_patterns:
                if pattern.search(text):
                    score += 1
                    if score >= MIN_SCORE:
                        break
        if score >= MIN_SCORE:
            matched.add(slug)
    return matched


def slugify(raw: str) -> str:
    """Normalize a custom tag name to a URL/search-safe slug (empty if too short)."""
    folded = fold(raw.lstrip("/").strip())
    slug = re.sub(r"[^\w]+", "-", folded, flags=re.UNICODE).strip("-_")
    slug = slug.replace("_", "-")
    slug = re.sub(r"-{2,}", "-", slug)[:32].strip("-")
    return slug if len(slug) >= 2 else ""


def seed_builtin_tags(db: sqlite3.Connection) -> None:
    """Ensure all built-in tag definitions exist with current labels and colors."""
    db.executemany(
        "INSERT INTO tags (slug, label_de, label_en, color, builtin) "
        "VALUES (?, ?, ?, ?, 1) "
        "ON CONFLICT (slug) DO UPDATE SET "
        "label_de = excluded.label_de, label_en = excluded.label_en, "
        "color = excluded.color, builtin = 1",
        [
            (item.slug, item.label_de, item.label_en, item.color)
            for item in (*BUILTIN_RULES, *EMAIL_PROVIDER_TAGS.values())
        ],
    )


def provider_tag_slug(provider: str) -> str | None:
    """Return the built-in tag slug for an email provider, or None for custom IMAP."""
    tag = EMAIL_PROVIDER_TAGS.get(provider.strip().lower())
    return tag.slug if tag is not None else None


def apply_provider_tag(db: sqlite3.Connection, doc_id: int, provider: str) -> bool:
    """Attach an email provider tag with source='provider', honoring removed overrides."""
    slug = provider_tag_slug(provider)
    if slug is None:
        return False
    cur = db.execute(
        "INSERT OR IGNORE INTO document_tags (doc_id, tag, source) VALUES (?, ?, 'provider')",
        (doc_id, slug),
    )
    return cur.rowcount > 0


def backfill_email_provider_tags(db: sqlite3.Connection) -> int:
    """Tag existing email-imported documents with their provider tag if not yet tagged/removed."""
    cur = db.execute(
        "INSERT OR IGNORE INTO document_tags (doc_id, tag, source) "
        "SELECT m.doc_id, "
        "       CASE LOWER(a.provider) "
        "           WHEN 'gmail' THEN 'google-mail' "
        "           WHEN 'icloud' THEN 'icloud-mail' "
        "       END, "
        "       'provider' "
        "FROM document_email_meta m "
        "JOIN email_accounts a ON a.id = m.account_id "
        "JOIN documents d ON d.id = m.doc_id "
        "WHERE LOWER(a.provider) IN ('gmail', 'icloud')"
    )
    return max(0, cur.rowcount)


def sync_account_provider_tags(db: sqlite3.Connection, account_id: int, provider: str) -> bool:
    """Update source='provider' tags for an account's docs after a provider change.

    Preserves 'manual' and 'removed' rows. Returns True if any tag row changed.
    """
    next_slug = provider_tag_slug(provider)
    all_slugs = tuple(tag.slug for tag in EMAIL_PROVIDER_TAGS.values())
    placeholders = ",".join("?" * len(all_slugs))
    if next_slug is None:
        deleted = db.execute(
            "DELETE FROM document_tags "
            f"WHERE source = 'provider' AND tag IN ({placeholders}) "
            "AND doc_id IN (SELECT doc_id FROM document_email_meta WHERE account_id = ?)",
            (*all_slugs, account_id),
        ).rowcount
        return deleted > 0

    deleted = db.execute(
        "DELETE FROM document_tags "
        f"WHERE source = 'provider' AND tag IN ({placeholders}) AND tag != ? "
        "AND doc_id IN (SELECT doc_id FROM document_email_meta WHERE account_id = ?)",
        (*all_slugs, next_slug, account_id),
    ).rowcount
    inserted = db.execute(
        "INSERT OR IGNORE INTO document_tags (doc_id, tag, source) "
        "SELECT m.doc_id, ?, 'provider' "
        "FROM document_email_meta m "
        "JOIN documents d ON d.id = m.doc_id "
        "WHERE m.account_id = ?",
        (next_slug, account_id),
    ).rowcount
    return (deleted + inserted) > 0


def apply_auto_tags(db: sqlite3.Connection, doc_id: int, slugs: set[str]) -> bool:
    """Update auto-assigned tags for doc_id while preserving manual and removed tags.

    Returns True if the document's active tag set changed.
    """
    existing = db.execute(
        "SELECT tag, source FROM document_tags WHERE doc_id = ?",
        (doc_id,),
    ).fetchall()
    before_active = {row["tag"] for row in existing if row["source"] != "removed"}
    stale_auto = [
        row["tag"] for row in existing if row["source"] == "auto" and row["tag"] not in slugs
    ]
    if stale_auto:
        db.executemany(
            "DELETE FROM document_tags WHERE doc_id = ? AND tag = ? AND source = 'auto'",
            [(doc_id, tag) for tag in stale_auto],
        )
    if slugs:
        db.executemany(
            "INSERT OR IGNORE INTO document_tags (doc_id, tag, source) VALUES (?, ?, 'auto')",
            [(doc_id, slug) for slug in sorted(slugs)],
        )
    db.execute(
        "UPDATE documents SET tags_version = ? WHERE id = ?",
        (RULES_VERSION, doc_id),
    )
    after_active = {
        row["tag"]
        for row in db.execute(
            "SELECT tag FROM document_tags WHERE doc_id = ? AND source != 'removed'",
            (doc_id,),
        )
    }
    return after_active != before_active


def resolve_tag(db: sqlite3.Connection, raw: str) -> str | None:
    """Resolve a slug, folded label, or built-in alias to a canonical tag slug in DB."""
    cleaned = raw.lstrip("/").strip()
    if not cleaned:
        return None
    folded = fold(cleaned)
    slug_candidate = slugify(cleaned)

    rows = db.execute("SELECT slug, label_de, label_en FROM tags").fetchall()
    known_slugs = {row["slug"] for row in rows}

    if cleaned in known_slugs:
        return cleaned
    if folded in known_slugs:
        return folded
    if slug_candidate in known_slugs:
        return slug_candidate
    for row in rows:
        if fold(row["label_de"]) == folded or fold(row["label_en"]) == folded:
            return row["slug"]
    alias = _ALIASES.get(folded) or _ALIASES.get(slug_candidate)
    if alias and alias in known_slugs:
        return alias
    return None


def _active_tags(db: sqlite3.Connection, doc_id: int) -> list[str]:
    rows = db.execute(
        "SELECT tag FROM document_tags WHERE doc_id = ? AND source != 'removed' ORDER BY tag",
        (doc_id,),
    ).fetchall()
    return [row["tag"] for row in rows]


def add_manual_tag(db: sqlite3.Connection, doc_id: int, raw: str) -> list[str]:
    """Attach an existing or new custom tag as 'manual' on doc_id."""
    cleaned = " ".join(raw.lstrip("/").split())[:40]
    slug = resolve_tag(db, cleaned)
    if slug is None:
        slug = slugify(cleaned)
        if not slug:
            raise ValueError("invalid tag")
        db.execute(
            "INSERT OR IGNORE INTO tags (slug, label_de, label_en, color, builtin) "
            "VALUES (?, ?, ?, 'slate', 0)",
            (slug, cleaned, cleaned),
        )
    db.execute(
        "INSERT INTO document_tags (doc_id, tag, source) VALUES (?, ?, 'manual') "
        "ON CONFLICT (doc_id, tag) DO UPDATE SET source = 'manual'",
        (doc_id, slug),
    )
    return _active_tags(db, doc_id)


def remove_tag(db: sqlite3.Connection, doc_id: int, raw_slug: str) -> list[str]:
    """Remove a tag from doc_id, blocking built-in auto re-tagging across rescans."""
    slug = resolve_tag(db, raw_slug) or raw_slug.lstrip("/").strip()
    row = db.execute("SELECT slug, builtin FROM tags WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        return _active_tags(db, doc_id)
    if row["builtin"]:
        db.execute(
            "INSERT INTO document_tags (doc_id, tag, source) VALUES (?, ?, 'removed') "
            "ON CONFLICT (doc_id, tag) DO UPDATE SET source = 'removed'",
            (doc_id, slug),
        )
    else:
        db.execute("DELETE FROM document_tags WHERE doc_id = ? AND tag = ?", (doc_id, slug))
        still_used = db.execute(
            "SELECT 1 FROM document_tags WHERE tag = ? LIMIT 1",
            (slug,),
        ).fetchone()
        if still_used is None:
            db.execute("DELETE FROM tags WHERE slug = ? AND builtin = 0", (slug,))
    return _active_tags(db, doc_id)


def document_tags_map(db: sqlite3.Connection, doc_ids: set[int]) -> dict[int, list[str]]:
    """Map each doc_id to its sorted list of active tag slugs."""
    if not doc_ids:
        return {}
    ids = sorted(doc_ids)
    result: dict[int, list[str]] = {}
    for start in range(0, len(ids), CHUNK_SIZE):
        chunk = ids[start : start + CHUNK_SIZE]
        rows = db.execute(
            f"SELECT doc_id, tag FROM document_tags "
            f"WHERE source != 'removed' AND doc_id IN ({','.join('?' * len(chunk))}) "
            f"ORDER BY doc_id, tag",
            chunk,
        )
        for doc_id, tag in rows:
            result.setdefault(doc_id, []).append(tag)
    return result


def list_tags(db: sqlite3.Connection, active_doc_ids: set[int]) -> list[dict]:
    """Return all tags with deduplicated active document counts."""
    counts: dict[str, int] = {}
    if active_doc_ids:
        ids = sorted(active_doc_ids)
        for start in range(0, len(ids), CHUNK_SIZE):
            chunk = ids[start : start + CHUNK_SIZE]
            rows = db.execute(
                f"SELECT tag, COUNT(*) FROM document_tags "
                f"WHERE source != 'removed' AND doc_id IN ({','.join('?' * len(chunk))}) "
                f"GROUP BY tag",
                chunk,
            )
            for tag, count in rows:
                counts[tag] = counts.get(tag, 0) + count

    tags = [
        {
            "slug": row["slug"],
            "label_de": row["label_de"],
            "label_en": row["label_en"],
            "color": row["color"],
            "builtin": bool(row["builtin"]),
            "count": counts.get(row["slug"], 0),
        }
        for row in db.execute("SELECT slug, label_de, label_en, color, builtin FROM tags")
    ]
    return sorted(tags, key=lambda item: (-item["count"], item["slug"]))
