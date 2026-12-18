"""The termination points of the selected lines: their first and last stops plus the depots.

The deadhead calculation uses them as a set (get_final_stop_ids); write() stores them as an input file of
the optimization (see optimizer_input.py)."""
import pandas as pd
from pathlib import Path

class TerminationPoints():

    def __init__(
            self,
            routes_root,
            depots: tuple,
        ):
        self.ROUTE_ROOT = routes_root
        self.depots = depots

    def get_final_stop_ids(self) -> set[str]:
        # Store unique final stop IDs
        final_stop_ids = set()

        # Collect unique final stop IDs
        for route in self.ROUTE_ROOT.findall("route"):
            stops = route.findall("stop")
            if stops:
                final_stop_ids.add(stops[0].get("busStop"))
                final_stop_ids.add(stops[-1].get("busStop"))
        for depot in self.depots:
            final_stop_ids.add(f"bs_{depot}")
        return final_stop_ids

    def write(self, output_file: Path) -> None:
        """One termination point per line, the input file of the optimization."""
        df = pd.DataFrame(self.get_final_stop_ids())
        df.to_csv(output_file, index=False, sep=";", header= False)
