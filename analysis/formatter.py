def title(title: str):
    print(f"\n{'=' * 30} {title} {'=' * 30}")

def subtitle(subtitle: str):
    print(f"\n{'-' * 10} {subtitle} {'-' * 10}")

def line(text=""):
    print(text)

def note(text: str = ""):
    """ An indented line of text """
    line(f"  {text}")

def histogram(counts, width: int = 50, symbol: str = "#", percent: bool = False):
    """ Displays a histogram visual in the terminal; percent=True adds each count's share of the total """
    pairs = counts.items() if hasattr(counts, "items") else counts   # a dict, or (label, count) pairs
    items = [(str(label), int(count)) for label, count in pairs]
    if not items:
        line("  (no data)")
        return

    label_width = max(len(label) for label, _ in items)
    count_width = len(str(max(count for _, count in items)))
    largest = max(count for _, count in items) or 1
    total = sum(count for _, count in items)

    for label, count in items:
        bar = symbol * round(count / largest * width)
        share = f" {100 * count / total:5.1f}%" if percent and total else ""
        line(f"  {label:>{label_width}} | {bar:<{width}} {count:>{count_width}}{share}")


def distribution(values, decimals: int = 1, name: str = "", thousands: bool = True):
    """ Very similar to .describe(), but prints in a horizontal fashion to take up less space vertically """
    sep = "," if thousands else ""
    stats = values.describe()
    labels = ["count", "mean", "std", "min", "25%", "50%", "75%", "max"]
    cells = [f"{int(stats['count'])}"] + [f"{stats[k]:{sep}.{decimals}f}" for k in labels[1:]]
    widths = [max(len(label), len(cell)) for label, cell in zip(labels, cells)]

    prefix = f"  {name:<{len(name)}}  " if name else "  "
    blank = " " * len(prefix)
    line(blank + "  ".join(label.rjust(w) for label, w in zip(labels, widths)))
    line(prefix + "  ".join(cell.rjust(w) for cell, w in zip(cells, widths)))


def table(headers, rows, right=None):
    """ A text table; numeric columns (and the column indexes in `right`) are right-aligned, None shows as '-' """
    if not rows:
        line("  (no data)")
        return
    cells = [[str(h) for h in headers]] + [[_cell(v) for v in row] for row in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    numeric = {i for i in range(len(headers))
               if all(isinstance(row[i], (int, float)) or row[i] in (None, "-") for row in rows)}
    align_right = numeric | set(right or ())
    for n, row in enumerate(cells):
        text = "  ".join(c.rjust(w) if i in align_right else c.ljust(w) for i, (c, w) in enumerate(zip(row, widths)))
        line(f"  {text.rstrip()}")
        if n == 0:
            line("  " + "  ".join("-" * w for w in widths))

def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)
