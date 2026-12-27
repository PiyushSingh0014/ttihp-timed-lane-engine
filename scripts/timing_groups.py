#!/usr/bin/env python3
"""Group the failing setup paths of a LibreLane STA report by register name.

    python3 scripts/timing_groups.py runs/wokwi/*-stapostpnr/nom_slow_*/max.rpt final.nl.v

The report names only cell instances (_44683_), so names come from the netlist: a register is
named after the net on its Q pin. Each failing endpoint counts once, by its worst path.
"""
import re
import sys
from collections import defaultdict

MAX_GROUPS = 80


def main(report, netlist):
    q_net = {}
    for m in re.finditer(r"^\s*sg13cmos5l_\w+ (\S+) \((.*?)\);", open(netlist).read(), re.S | re.M):
        q = re.search(r"\.Q\(\s*(.*?)\s*\)", m.group(2), re.S)
        if q:
            q_net[m.group(1)] = q.group(1)

    def group(cell):
        name = q_net.get(cell, cell).replace("\\", "").replace(" ", "").replace("g_on.u_lane.", "")
        return re.sub(r"(?<!g_lane)\[\d+\]", "[*]", name)

    worst = {}
    for path in re.split(r"(?m)^Startpoint: ", open(report).read())[1:]:
        end = re.search(r"(?m)^Endpoint: (\S+)", path)
        slack = re.search(r"(?m)^\s*(-?[\d.]+)\s+slack", path)
        if end and slack:
            s = float(slack.group(1))
            if s < 0 and (end.group(1) not in worst or s < worst[end.group(1)][0]):
                worst[end.group(1)] = (s, path.split()[0])

    groups = defaultdict(list)
    for end, (s, start) in worst.items():
        groups[(group(start), group(end))].append(s)
    print(f"{len(worst)} failing endpoints in the report")
    for (start, end), slacks in sorted(groups.items(), key=lambda g: min(g[1]))[:MAX_GROUPS]:
        print(f"{min(slacks):8.2f} ns  {len(slacks):4d}  {start} -> {end}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
