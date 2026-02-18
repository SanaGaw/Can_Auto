from pathlib import Path
import re

p = Path("CAN_Knowledge_GUI.py")
lines = p.read_text(encoding="utf-8", errors="replace").splitlines(True)

fixed = []
for line in lines:
    # keep empty lines as-is
    if line.strip() == "":
        fixed.append(line.rstrip("\n") + "\n")
        continue

    # count leading spaces (tabs should already be removed, but just in case)
    line2 = line.replace("\t", "    ")
    m = re.match(r"^( +)", line2)
    if not m:
        fixed.append(line2.rstrip("\n") + "\n")
        continue

    n = len(m.group(1))
    # normalize to nearest lower multiple of 4 (safe for most python files)
    n2 = (n // 4) * 4
    fixed.append((" " * n2) + line2[n:].rstrip("\n") + "\n")

p.write_text("".join(fixed), encoding="utf-8")
print("Indentation normalized (multiples of 4).")
