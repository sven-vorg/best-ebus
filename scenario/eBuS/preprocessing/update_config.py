from pathlib import Path
from typing import Any, Optional

from lxml import etree

def update_sumo_config(
    file: Path,
    attribute: str,
    value: Any,
    section: Optional[str] = None,
    create_if_missing: bool = True,
) -> None:
    """
    Update (or create) an option in a SUMO .sumocfg file and save it in place.

    Args:
        file: Path to the .sumocfg file.
        attribute: Option name, e.g. "net-file", "route-files", "end".
        value: New value. Lists/tuples are joined with ", " (useful for
            route-files / additional-files). Booleans become "true"/"false".
        section: Parent section (e.g. "input", "output", "time"), used only
                when the option doesn't exist yet and has to be created.
        create_if_missing: If False, raise KeyError when the option is absent.
    """
    file = Path(file)

    # remove_blank_text lets pretty_print re-indent the whole file cleanly
    parser = etree.XMLParser(remove_blank_text=True)
    tree = etree.parse(str(file), parser)
    root = tree.getroot()

    # Normalise the value to a string
    if isinstance(value, bool):
        value = str(value).lower()
    elif isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value)
    else:
        value = str(value)

    element = root.find(f".//{attribute}")

    if element is not None:
        element.set("value", value)
    elif create_if_missing:
        if section is None:
            raise ValueError(
                f"'{attribute}' not found in {file.name}; "
                "pass `section` (e.g. 'input', 'output', 'time') to create it."
            )
        parent = root.find(section)
        if parent is None:
            parent = etree.SubElement(root, section)
        etree.SubElement(parent, attribute, value=value)
    else:
        raise KeyError(f"'{attribute}' not found in {file}")

    tree.write(
        str(file),
        pretty_print=True,
        xml_declaration=True,
        encoding="UTF-8",
    )