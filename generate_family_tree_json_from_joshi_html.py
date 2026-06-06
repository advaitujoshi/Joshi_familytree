import json
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
SOURCE_DIR = APP_DIR.parent / "joshi_familytree" / "myFamily" / "html"
OUTPUT_JSON = APP_DIR / "data" / "family-tree.from-html.json"
OUTPUT_JS = APP_DIR / "data" / "family-tree.from-html.js"

SPACE_RE = re.compile(r"\s+")
RIN_RE = re.compile(r"\(RIN:\s*(\d+)\)", re.I)
PERSON_NAME_OVERRIDES = {
    "214": "Advait JOSHI",
}
FAMILY_CHILD_OVERRIDES = {
    "fam059": [
        {"name": "Saniya JOSHI"},
    ],
    "fam063": [
        {"name": "Mihika GODBOLE"},
    ],
}
CHILD_FAMILY_OVERRIDES = {
    ("fam001", "1"): {
        "familyId": "fam-bhushan-chinchalkar-aditi-joglekar",
        "members": [
            {"name": "Bhushan CHINCHALKAR", "rin": "1"},
            {"name": "Aditi Joglekar"},
        ],
        "children": [
            {"name": "Sammit CHINCHALKAR"},
            {"name": "Soumik CHINCHALKAR"},
        ],
    },
}


def clean_text(value):
    return SPACE_RE.sub(" ", (value or "").replace("\xa0", " ")).strip()


def slugify(value):
    value = clean_text(value).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    return value or "item"


def parse_rin(text):
    match = RIN_RE.search(text or "")
    return match.group(1) if match else None


def parse_child_name(text):
    cleaned = clean_text(text or "")
    cleaned = re.sub(r"^\d+\.\s*", "", cleaned)
    cleaned = clean_text(RIN_RE.sub("", cleaned))
    return cleaned or "Unknown Member"


class SectionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.household_members = []
        self.current_member = None
        self.capture_bold = False
        self.capture_anchor = False
        self.current_anchor_href = None
        self.pending_parent_member = None
        self.child_rows = []
        self.current_row = None
        self.current_cell_index = None
        self.current_row_cell_count = 0
        self.capture_events_heading = False
        self.current_note_name = None
        self.current_note_items = []
        self.notes = {}
        self.capture_li = False
        self.li_parts = []
        self.div_stack = []
        self.in_children = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        class_name = attrs.get("class", "")

        if tag == "div":
            self.div_stack.append(class_name)
            if class_name == "children":
                self.in_children = True

        if tag == "b" and self.div_stack and self.div_stack[-1] == "household":
            self.capture_bold = True
            self.current_member = {"name_parts": [], "tail_parts": [], "parentFamilyId": None}
            self.household_members.append(self.current_member)
        elif tag == "a":
            self.capture_anchor = True
            self.current_anchor_href = attrs.get("href", "")
            if self.pending_parent_member is not None:
                self.pending_parent_member["parentFamilyId"] = self.current_anchor_href[:-5]
                self.pending_parent_member = None
            if self.current_row is not None and self.current_cell_index == 1 and self.current_anchor_href:
                self.current_row[1] += f" {self.current_anchor_href} "
        elif tag == "tr" and self.in_children:
            self.current_row = ["", ""]
            self.current_row_cell_count = 0
        elif tag == "td" and self.current_row is not None:
            self.current_cell_index = min(self.current_row_cell_count, 1)
            self.current_row_cell_count += 1
        elif tag == "div" and class_name == "events":
            self.current_note_name = None
            self.current_note_items = []
        elif tag == "p" and self.div_stack and self.div_stack[-1] == "events":
            self.capture_events_heading = True
        elif tag == "li" and self.div_stack and self.div_stack[-1] == "events":
            self.capture_li = True
            self.li_parts = []

    def handle_endtag(self, tag):
        if tag == "b" and self.capture_bold:
            self.capture_bold = False
        elif tag == "a" and self.capture_anchor:
            self.capture_anchor = False
            self.current_anchor_href = None
        elif tag == "td":
            self.current_cell_index = None
        elif tag == "tr" and self.current_row is not None:
            self.child_rows.append(tuple(self.current_row))
            self.current_row = None
            self.current_cell_index = None
            self.current_row_cell_count = 0
        elif tag == "p" and self.capture_events_heading:
            self.capture_events_heading = False
        elif tag == "li" and self.capture_li:
            self.capture_li = False
            text = clean_text("".join(self.li_parts))
            if text:
                self.current_note_items.append(text)
        elif tag == "div":
            class_name = self.div_stack.pop() if self.div_stack else ""
            if class_name == "children":
                self.in_children = False
            elif class_name == "events" and self.current_note_name:
                self.notes[self.current_note_name] = "\n".join(self.current_note_items)

    def handle_data(self, data):
        if self.capture_bold and self.current_member is not None:
            self.current_member["name_parts"].append(data)
            return

        if self.household_members and self.div_stack and self.div_stack[-1] == "household":
            current = self.household_members[-1]
            current["tail_parts"].append(data)
            if re.search(r"\b(?:son|daughter)\s+of\b", data, re.I):
                self.pending_parent_member = current

        if self.current_row is not None and self.current_cell_index is not None:
            self.current_row[self.current_cell_index] += data

        if self.capture_events_heading:
            heading = clean_text(data)
            match = re.match(r"Notes for\s+(.+?):$", heading, re.I)
            if match:
                self.current_note_name = clean_text(match.group(1))

        if self.capture_li:
            self.li_parts.append(data)


def parse_html_sections(text):
    parser = SectionParser()
    parser.feed(text)
    return parser


def ensure_person(people_by_id, id_counts, person_id, name, notes=""):
    if person_id and person_id in people_by_id:
        person = people_by_id[person_id]
        if name and person["name"].startswith("Unknown"):
            person["name"] = name
            person["photo"] = f"images/{slugify(name)}.jpg"
        if notes:
            merged = [part for part in [person.get("notes", ""), notes] if part]
            person["notes"] = "\n".join(dict.fromkeys(merged))
        return person["id"]

    base = f"rin-{person_id}" if person_id else slugify(name)
    id_counts[base] += 1
    resolved_id = base if id_counts[base] == 1 else f"{base}-{id_counts[base]}"
    resolved_name = name or "Unknown Member"
    people_by_id[person_id or resolved_id] = {
        "id": resolved_id,
        "name": resolved_name,
        "photo": f"images/{slugify(resolved_name)}.jpg",
        "notes": notes or "",
        "legacyCode": person_id or None,
    }
    return resolved_id


def parse_family_page(path, people_by_key, person_id_counts):
    parser = parse_html_sections(path.read_text(encoding="utf-8"))
    notes_by_name = parser.notes

    members = []
    for raw_member in parser.household_members:
        name = clean_text("".join(raw_member["name_parts"])) or "Unknown Member"
        tail = clean_text("".join(raw_member["tail_parts"]))
        rin = parse_rin(tail)
        member_id = ensure_person(
            people_by_key,
            person_id_counts,
            rin,
            name,
            notes_by_name.get(name, ""),
        )
        parent_family_id = raw_member.get("parentFamilyId")
        if parent_family_id and not parent_family_id.startswith("fam"):
            parent_family_id = None
        members.append(
            {
                "personId": member_id,
                "name": name,
                "rin": rin,
                "parentFamilyId": parent_family_id,
            }
        )

    child_links = []
    child_leaf_members = []
    for first_cell, second_cell in parser.child_rows:
        child_name = parse_child_name(first_cell)
        rin = parse_rin(first_cell)
        child_id = ensure_person(
            people_by_key,
            person_id_counts,
            rin,
            child_name,
            notes_by_name.get(child_name, ""),
        )

        linked_family_id = None
        match = re.search(r"(fam\d+)\.html", second_cell or "", re.I)
        if match:
            linked_family_id = match.group(1)

        if linked_family_id:
            child_links.append(linked_family_id)
        else:
            child_leaf_members.append({"personId": child_id, "name": child_name, "rin": rin})

    member_names = [member["name"] for member in members]
    label = " & ".join(member_names) if member_names else path.stem

    for child in FAMILY_CHILD_OVERRIDES.get(path.stem, []):
        child_id = ensure_person(
            people_by_key,
            person_id_counts,
            child.get("rin"),
            child["name"],
            child.get("notes", ""),
        )
        child_leaf_members.append(
            {
                "personId": child_id,
                "name": child["name"],
                "rin": child.get("rin"),
            }
        )

    return {
        "id": path.stem,
        "label": label,
        "sourceLabel": label,
        "memberIds": [member["personId"] for member in members],
        "members": members,
        "childFamilyLinks": child_links,
        "childLeafMembers": child_leaf_members,
    }


def build_payload():
    people_by_key = {}
    person_id_counts = Counter()
    real_families = []

    for path in sorted(SOURCE_DIR.glob("fam*.html")):
        real_families.append(parse_family_page(path, people_by_key, person_id_counts))

    real_family_ids = {family["id"] for family in real_families}
    families = {family["id"]: family for family in real_families}
    synthetic_leaf_families = []
    synthetic_override_families = []
    leaf_counts = Counter()

    for family in real_families:
        remaining_child_leaves = []
        for child in family["childLeafMembers"]:
            override = CHILD_FAMILY_OVERRIDES.get((family["id"], child.get("rin")))
            if override:
                member_ids = []
                for member in override["members"]:
                    member_ids.append(
                        ensure_person(
                            people_by_key,
                            person_id_counts,
                            member.get("rin"),
                            member["name"],
                            member.get("notes", ""),
                        )
                    )
                override_children = []
                for override_child in override["children"]:
                    child_id = ensure_person(
                        people_by_key,
                        person_id_counts,
                        override_child.get("rin"),
                        override_child["name"],
                        override_child.get("notes", ""),
                    )
                    override_children.append(
                        {
                            "personId": child_id,
                            "name": override_child["name"],
                            "rin": override_child.get("rin"),
                        }
                    )
                synthetic_override_families.append(
                    {
                        "id": override["familyId"],
                        "label": " & ".join(member["name"] for member in override["members"]),
                        "sourceLabel": " & ".join(member["name"] for member in override["members"]),
                        "memberIds": member_ids,
                        "members": [],
                        "childFamilyLinks": [],
                        "childLeafMembers": override_children,
                        "forcedParentId": family["id"],
                    }
                )
                continue
            remaining_child_leaves.append(child)

        family["childLeafMembers"] = remaining_child_leaves

    families_with_leaf_children = [*real_families, *synthetic_override_families]

    for family in families_with_leaf_children:
        for child in family["childLeafMembers"]:
            base = f"leaf-{child['rin']}" if child["rin"] else f"leaf-{slugify(child['name'])}"
            leaf_counts[base] += 1
            leaf_id = base if leaf_counts[base] == 1 else f"{base}-{leaf_counts[base]}"
            synthetic_leaf_families.append(
                {
                    "id": leaf_id,
                    "label": child["name"],
                    "sourceLabel": child["name"],
                    "memberIds": [child["personId"]],
                    "members": [],
                    "childFamilyLinks": [],
                    "childLeafMembers": [],
                    "forcedParentId": family["id"],
                }
            )

    for family in synthetic_override_families:
        families[family["id"]] = family

    for family in synthetic_leaf_families:
        families[family["id"]] = family

    parent_by_family = {}
    for family in real_families:
        candidate_parents = [
            member["parentFamilyId"]
            for member in family["members"]
            if member["parentFamilyId"] in real_family_ids
        ]
        if candidate_parents:
            parent_by_family[family["id"]] = candidate_parents[0]

    for family in synthetic_leaf_families:
        parent_by_family[family["id"]] = family["forcedParentId"]
    for family in synthetic_override_families:
        parent_by_family[family["id"]] = family["forcedParentId"]

    root_children = []
    child_ids_by_parent = {family_id: [] for family_id in families}
    for family_id, family in families.items():
        parent_id = parent_by_family.get(family_id)
        if parent_id:
            child_ids_by_parent.setdefault(parent_id, []).append(family_id)
        else:
            root_children.append(family_id)

    synthetic_root_id = "fam-joshi-family"
    synthetic_root_person_id = ensure_person(
        people_by_key,
        person_id_counts,
        None,
        "Joshi Family",
        "",
    )
    child_ids_by_parent[synthetic_root_id] = sorted(root_children)

    visited = set()

    def assign_generation(family_id, generation):
        if family_id in visited:
            return
        visited.add(family_id)
        families[family_id]["generation"] = generation
        for child_id in child_ids_by_parent.get(family_id, []):
            assign_generation(child_id, generation + 1)

    for root_id in sorted(root_children):
        assign_generation(root_id, 1)

    families_output = [
        {
            "id": synthetic_root_id,
            "label": "Joshi Family",
            "sourceLabel": "Joshi Family",
            "generation": 0,
            "memberIds": [synthetic_root_person_id],
            "childFamilyIds": sorted(root_children),
        }
    ]

    for family_id in sorted(families):
        family = families[family_id]
        families_output.append(
            {
                "id": family["id"],
                "label": family["label"],
                "sourceLabel": family["sourceLabel"],
                "generation": family.get("generation", 1),
                "memberIds": family["memberIds"],
                "childFamilyIds": sorted(child_ids_by_parent.get(family_id, [])),
                "legacyCode": family["id"],
            }
        )

    people = []
    for person in people_by_key.values():
        legacy_code = person.get("legacyCode")
        if legacy_code in PERSON_NAME_OVERRIDES:
            person["name"] = PERSON_NAME_OVERRIDES[legacy_code]
            person["photo"] = f"images/{slugify(person['name'])}.jpg"
        output = {
            "id": person["id"],
            "name": person["name"],
            "photo": person["photo"],
            "notes": person.get("notes", ""),
        }
        if person.get("legacyCode"):
            output["legacyCode"] = person["legacyCode"]
        people.append(output)

    people.sort(key=lambda person: person["name"].lower())

    payload = {
        "meta": {
            "title": "Joshi Family Tree",
            "format": "family-tree-json-v1",
            "source": str(SOURCE_DIR / "index.html"),
            "rootFamilyIds": [synthetic_root_id],
            "familyCount": len(families_output),
            "personCount": len(people),
        },
        "people": people,
        "families": families_output,
    }

    json_text = json.dumps(payload, indent=2, ensure_ascii=True)
    OUTPUT_JSON.write_text(json_text + "\n", encoding="utf-8")
    OUTPUT_JS.write_text(f"window.familyTreeData = {json_text};\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    result = build_payload()
    print(
        f"Wrote {OUTPUT_JSON} with {result['meta']['familyCount']} families and "
        f"{result['meta']['personCount']} people"
    )
