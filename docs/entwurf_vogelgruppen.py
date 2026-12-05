# SPDX-License-Identifier: GPL-3.0-or-later
"""
Entwurf: Rufaktivität der Vögel als eingerückte Liste mit Balken
(Alle → Vogelgruppe → Art), aus den Beispieldaten in examples/.

    python docs/entwurf_vogelgruppen.py

Gezählt werden Minuten mit mindestens einer Erkennung je Art und Standort.
Der dunkle Teil eines Balkens sind Minuten mit Confidence >= 0,7, der helle
Teil nur mit niedrigerer Confidence. Gruppen stammen aus den
Abschnittsüberschriften in artnamen_de.csv.
"""

import csv
import datetime as dt
import glob
import os
import re
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "docs", "entwurf_vogelgruppen.png")
HIGH = 0.7
MIN_MINUTES = 5          # seltenere Arten je Gruppe zusammenfassen
NOT_BIRD_GROUPS = {"Säugetiere", "Amphibien", "Heuschrecken"}

GROUP_COLORS = {
    "Eulen und Nachtschwalben": "#6D4C9F",
    "Singvögel": "#3E8E5A",
    "Tauben, Kuckuck, Segler, Rackenvögel": "#C0782B",
    "Rallen": "#2F7FA3",
    "Gänse, Schwäne, Enten": "#2F5FB3",
    "Limikolen": "#B5476B",
    "Greifvögel und Falken": "#8A5A3C",
    "Reiher, Störche, Kraniche": "#4A7A7A",
    "Spechte": "#A33B3B",
}
FALLBACK = "#6B7280"


def load_groups():
    groups, current = {}, None
    with open(os.path.join(REPO, "artnamen_de.csv"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("#"):
                current = line[1:].strip()
            elif line and current and "," in line:
                sci, de = line.split(",", 1)
                groups[sci] = (current, de)
    return groups


def load_minutes(groups):
    """{(gruppe, art): {minute_key: max_conf}}"""
    minutes = defaultdict(dict)
    for path in glob.glob(os.path.join(REPO, "examples", "Card *", "*CombinedTable.csv")):
        site = os.path.basename(os.path.dirname(path))
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sci = row["Scientific name"]
                if sci not in groups or groups[sci][0] in NOT_BIRD_GROUPS:
                    continue
                m = re.search(r"_(\d{8})_(\d{6})\.", row["File"])
                if not m:
                    continue
                start = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                t = start + dt.timedelta(seconds=float(row["Start (s)"]))
                key = (site, t.strftime("%Y%m%d%H%M"))
                group, de = groups[sci]
                conf = float(row["Confidence"])
                d = minutes[(group, de)]
                d[key] = max(d.get(key, 0), conf)
    return minutes


def main():
    groups = load_groups()
    minutes = load_minutes(groups)

    all_keys = {}
    by_group = defaultdict(dict)
    for (g, de), d in minutes.items():
        by_group[g][de] = d
        gk = by_group[g].setdefault("__all__", {})
        for k, c in d.items():
            gk[k] = max(gk.get(k, 0), c)
            all_keys[k] = max(all_keys.get(k, 0), c)

    def split(d):
        hi = sum(1 for c in d.values() if c >= HIGH)
        return hi, len(d) - hi

    rows = [("Alle Vögel", "", *split(all_keys), 0, "#4A5568")]
    n_species = len(minutes)
    order = sorted(by_group, key=lambda g: -len(by_group[g]["__all__"]))
    for g in order:
        col = GROUP_COLORS.get(g, FALLBACK)
        species = {k: v for k, v in by_group[g].items() if k != "__all__"}
        rows.append(("sep",))
        rows.append((g, f"{len(species)} Art" + ("en" if len(species) != 1 else ""), *split(by_group[g]["__all__"]), 1, col))
        rest = {}
        small = [de for de, d in species.items() if len(d) < MIN_MINUTES]
        for de, d in sorted(species.items(), key=lambda kv: -len(kv[1])):
            if len(d) >= MIN_MINUTES or len(small) == 1:
                rows.append((de, "", *split(d), 2, col))
            else:
                for k, c in d.items():
                    rest[k] = max(rest.get(k, 0), c)
                rest.setdefault("__n__", 0)
                rest["__n__"] += 1
        if rest:
            n = rest.pop("__n__")
            rows.append((f"{n} weitere Arten", f"je < {MIN_MINUTES} min", *split(rest), 2, col))

    total = len(all_keys)
    hi_total = split(all_keys)[0]

    plt.rcParams["font.family"] = "Inter"
    n = sum(1 for r in rows if r[0] != "sep")
    nsep = len(rows) - n
    height = 2.1 + n * 0.27 + nsep * 0.12 + 0.6
    fig = plt.figure(figsize=(9, height), dpi=200)
    bg = "#FBFAF7"
    fig.patch.set_facecolor(bg)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 9)
    ax.set_ylim(height, 0)
    ax.axis("off")

    ax.text(.4, .55, f"{n_species} Vogelarten in {total} Minuten",
            fontsize=19, weight="bold", color="#1F2328", va="center")
    ax.text(.4, .95, "Minuten mit Rufaktivität je Vogelgruppe und Art · Motte 1 und 2 · "
            "alle Aufnahmenächte", fontsize=9, color="#6B7280", va="center")
    ax.text(.4, 1.25, f"davon {hi_total} Minuten ({hi_total / total:.0%}) mit Confidence ≥ "
            f"{HIGH:.1f}".replace(".", ","), fontsize=9, color="#6B7280", va="center")

    # Legende
    lx = 5.6
    ax.add_patch(Rectangle((lx, 1.17), .22, .13, fc="#4A5568"))
    ax.text(lx + .28, 1.24, "Confidence ≥ 0,7", fontsize=7.5, color="#4A5568", va="center")
    ax.add_patch(Rectangle((lx + 1.5, 1.17), .22, .13, fc="#4A5568", alpha=.3))
    ax.text(lx + 1.78, 1.24, "nur darunter", fontsize=7.5, color="#4A5568", va="center")

    BAR_X, BAR_W = 3.6, 4.6
    y = 1.75
    for r in rows:
        if r[0] == "sep":
            ax.plot([.4, 8.6], [y, y], color="#E4E1DA", lw=.8)
            y += .12
            continue
        name, sub, hi, lo, depth, col = r
        yc = y + .135
        size = {0: 10.5, 1: 9.5, 2: 8.5}[depth]
        weight = "bold" if depth < 2 else "normal"
        tx = .4 + depth * .22
        t = ax.text(tx, yc, name, fontsize=size, weight=weight, color="#1F2328", va="center")
        if sub:
            fig.canvas.draw() if depth == 0 else None
            ax.annotate(sub, xy=(1, .5), xycoords=t, xytext=(5, 0), textcoords="offset points",
                        fontsize=7, color="#9AA0A6", va="center")
        bh = {0: .16, 1: .14, 2: .11}[depth]
        ax.add_patch(Rectangle((BAR_X, yc - bh / 2), BAR_W, bh, fc="#EEECE6", ec="none"))
        w_hi = BAR_W * hi / total
        w_lo = BAR_W * lo / total
        ax.add_patch(Rectangle((BAR_X, yc - bh / 2), max(w_hi, .015), bh, fc=col, ec="none"))
        ax.add_patch(Rectangle((BAR_X + w_hi, yc - bh / 2), w_lo, bh, fc=col, alpha=.3, ec="none"))
        ax.text(8.6, yc, f"{hi + lo}", fontsize=size, weight=weight, color=col if depth else
                "#1F2328", ha="right", va="center")
        y += .27

    ax.text(.4, y + .2,
            "Balken: alle auf denselben Maßstab (volle Breite = alle Minuten). Minuten lassen sich "
            "nicht addieren: Rufen zwei Arten\nin derselben Minute, zählt die Minute bei beiden. "
            "Ungeprüfte BirdNET-Erkennungen, Gruppen nach artnamen_de.csv.",
            fontsize=7, color="#9AA0A6", va="top")

    fig.savefig(OUT, facecolor=bg)
    print(OUT, n_species, total)


if __name__ == "__main__":
    main()
