from lxml import etree
from pathlib import Path

class TypeBuilder:

    def __init__(
            self,
            template_file: Path,
            type_file: Path,
            constant_power_intake: int,
            energy_recuperation: float
        ) -> None:
        """template_file (e_type.add.xml of the repository) is only read; the result goes to type_file."""
        self.template_file = template_file
        self.type_file = type_file
        self.constant_power_intake = constant_power_intake
        self.energy_recuperation = energy_recuperation

    def run_update_types(self):
        """
        Write the vehicle types of the template to type_file, with the "Constant Power Intake" and
        "Energy Recuperation" values from the config in the matching params of every vType.
        """

        new_values = {
            "constantPowerIntake": self.constant_power_intake,
            "recuperationEfficiency": self.energy_recuperation,
        }

        tree = etree.parse(str(self.template_file))
        params = tree.getroot().xpath(
            ".//vType/param[@key='constantPowerIntake' or @key='recuperationEfficiency']"
        )

        for param in params:
            param.set("value", str(new_values[param.get("key")]))

        tree.write(str(self.type_file), encoding="UTF-8", xml_declaration=True)
