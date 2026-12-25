"""Finance storyboard rendered with libass vector paths and timed typography."""
import math
from bisect import bisect_left
from itertools import accumulate


def clean(text):
    return " ".join(str(text).translate(str.maketrans("", "", "{}\\")).split())


def timestamp(t):
    t = max(0.0, float(t))
    cs = round(t * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def box(w, h):
    w = max(1, round(w))
    h = max(1, round(h))
    return f"m 0 0 l {w} 0 {w} {h} 0 {h}"


def rbox(w, h, r=24):
    """Rounded rectangle vector path anchored at top-left (0,0)."""
    w, h = max(2, round(w)), max(2, round(h))
    r = max(0, min(round(r), w // 2, h // 2))
    if r == 0:
        return box(w, h)
    k = round(r * 0.5523)
    return (
        f"m {r} 0 l {w - r} 0 "
        f"b {w - r + k} 0 {w} {r - k} {w} {r} "
        f"l {w} {h - r} "
        f"b {w} {h - r + k} {w - r + k} {h} {w - r} {h} "
        f"l {r} {h} "
        f"b {r - k} {h} 0 {h - r + k} 0 {h - r} "
        f"l 0 {r} "
        f"b 0 {r - k} {r - k} 0 {r} 0"
    )


def circle(r):
    r = max(1, round(r))
    k = round(r * 0.5523)
    d = 2 * r
    return (
        f"m {r} 0 b {r+k} 0 {d} {r-k} {d} {r} {d} {r+k} {r+k} {d} {r} {d} "
        f"{r-k} {d} 0 {r+k} 0 {r} 0 {r-k} {r-k} 0 {r} 0"
    )


def format_inr(amount):
    """Format integer rupees in standard Indian numbering (e.g. 6,72,750)."""
    s = str(int(round(abs(amount))))
    if len(s) <= 3:
        res = s
    else:
        last3 = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        res = ",".join(groups) + "," + last3
    return f"-₹{res}" if amount < 0 else f"₹{res}"


def wrap_text(text, max_chars):
    """Insert ASS hard line breaks (\\N) to keep Marathi headlines/captions inside safe margins."""
    words = text.split()
    lines = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}".strip()
        if cur and len(cand) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return r"\N".join(lines)


def bgr(hex_rgb):
    c = hex_rgb.lstrip("#")
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&"


def storyboard(phrases, segments, width, height, duration):
    """Map spoken segment boundaries onto caption word counts, including pauses."""
    events = []
    cx = width // 2
    tall = height > width
    cy = 910 if tall else 525
    duration = max(0.5, float(duration))

    # Theme palette (alternating subtle scene backgrounds for visual rhythm)
    themes = [
        {"bg": "081621", "card": "0E2332", "card_hi": "143144", "accent": "64F5C1", "alt": "FFCA63", "ink": "F3F7FF", "muted": "94B0C2"},
        {"bg": "0B1A24", "card": "112836", "card_hi": "193A4D", "accent": "FFCA63", "alt": "64F5C1", "ink": "F7F9FC", "muted": "A0B8C7"},
        {"bg": "0E1526", "card": "16213B", "card_hi": "202F52", "accent": "7DD3FC", "alt": "64F5C1", "ink": "F4F7FF", "muted": "9CB0CE"},
        {"bg": "111820", "card": "192430", "card_hi": "243342", "accent": "6EE7B7", "alt": "FBBF24", "ink": "F8FAFC", "muted": "A3B3C2"},
    ]
    mint, amber, white, navy, slate_red = "64F5C1", "FFCA63", "F3F7FF", "102835", "FF7A7A"

    def draw(start, end, layer, x, y, color, body, size=0, fx="", anchor=5, alpha=""):
        if end <= start:
            return
        position = "" if r"\move" in fx else rf"\pos({round(x)},{round(y)})"
        alpha_tag = rf"\1a&H{alpha}&" if alpha else ""
        tags = rf"\an{anchor}{position}\bord0\shad0\1c{bgr(color)}{alpha_tag}"
        tags += rf"\fs{size}" if size else r"\p1"
        events.append(
            f"Dialogue: {layer},{timestamp(start)},{timestamp(end)},Caption,,0,0,0,,"
            f"{{{tags}{fx}}}{body}\n"
        )

    def grow(ms):
        return rf"\fscx0\t(0,{max(1, round(ms))},\fscx100)"

    def grow_y(ms):
        return rf"\fscy0\t(0,{max(1, round(ms))},\fscy100)"

    # Persistent top branding + overall progress bar
    top = 128 if tall else 48
    bar_margin = 76 if tall else 84
    bar_w = width - 2 * bar_margin
    draw(0, duration, 10, bar_margin, top, mint, "पैशांची शाळा", 42 if tall else 36, anchor=4)
    draw(0, duration, 10, width - bar_margin, top, "94B0C2", "आर्थिक साक्षरता · शैक्षणिक", 28 if tall else 24, anchor=6)
    draw(0, duration, 9, bar_margin, top + 34, "1F3947", rbox(bar_w, 8, 4), anchor=7)
    draw(0, duration, 10, bar_margin, top + 34, mint, rbox(bar_w, 8, 4),
         fx=grow(round(duration * 1000)), anchor=7)

    # Disclaimer footer (quiet, safe margin)
    footer_y = height - (110 if tall else 36)
    draw(0, duration, 9, cx, footer_y, "7A96A8",
         "शैक्षणिक उदाहरण • वैयक्तिक आर्थिक सल्ला नाही", 24 if tall else 20)

    # Caption track with dark rounded pill for legibility
    cap_y = 1485 if tall else 920
    cap_w = width - (110 if tall else 220)
    cap_h = 195 if tall else 128
    for phrase in phrases or []:
        text = clean(phrase["text"])
        if not text:
            continue
        start, end = float(phrase["start"]), float(phrase["end"])
        words = text.split()
        if not words:
            continue
        for i in range(0, len(words), 5):
            part_raw = " ".join(words[i:i+5])
            part = wrap_text(part_raw, 25 if tall else 48)
            a = start + (end - start) * i / len(words)
            b = min(end, start + (end - start) * (i + 5) / len(words))
            draw(a, b, 11, cx, cap_y, "051018", rbox(cap_w, cap_h, 24), alpha="28")
            draw(a, b, 12, cx, cap_y, white, part, 50 if tall else 52,
                 r"\fad(55,40)\fscy92\t(0,110,\fscy100)")

    segments = segments or [{"headline": "पैशांचा हिशोब", "text_marathi": " "}]
    phrase_list = phrases or [{"text": " ", "start": 0, "end": duration}]
    counts = list(accumulate(len(p["text"].split()) for p in phrase_list))
    weights = [max(1, len(str(s.get("text_marathi", "")).split())) for s in segments]
    bounds = [0.0]
    total_weight = sum(weights)
    for n in list(accumulate(weights))[:-1]:
        fraction = n / total_weight
        idx = bisect_left(counts, fraction * counts[-1]) + 1 if counts and counts[-1] > 0 else 0
        t = float(phrase_list[idx]["start"]) if idx < len(phrase_list) else duration * fraction
        bounds.append(min(duration, max(bounds[-1], t)))
    bounds.append(duration)

    for index, seg in enumerate(segments):
        start, end = bounds[index:index+2]
        if end <= start:
            continue
        theme = themes[index % len(themes)]
        accent = theme["accent"]
        alt = theme["alt"]
        card_col = theme["card"]
        card_hi = theme["card_hi"]

        # Section / beat pill badge (FFmpeg base color=0x081621 handles background fast without full-frame libass redraw)
        badge_y = 262 if tall else 142
        section_label = clean(seg.get("badge") or f"पायरी {index + 1}/{len(segments)}")
        draw(start, end, 3, cx, badge_y, card_hi, rbox(320 if tall else 280, 52, 26))
        draw(start, end, 4, cx, badge_y, accent, section_label, 28 if tall else 24)

        # Headline (safe wrap & responsive font size)
        headline_raw = clean(seg.get("headline") or "पैशांचा हिशोब")
        headline = wrap_text(headline_raw, 18 if tall else 30)
        head_fs = 74 if (tall and len(headline_raw) <= 22) else (62 if tall else 72)
        if len(headline_raw) > 30:
            head_fs = 54 if tall else 58
        pop = r"\fad(120,90)\fscx88\fscy88\t(0,220,\fscx103\fscy103)\t(220,330,\fscx100\fscy100)"
        draw(start, end, 5, cx, 392 if tall else 238, white, headline, head_fs, pop)

        # Subtle central stage card
        card_w = 928 if tall else 1480
        card_h = 690 if tall else 460
        draw(start, end, 2, cx, cy, card_col, rbox(card_w, card_h, 36))
        draw(start, end, 2, cx, cy - card_h // 2 + 4, accent, rbox(card_w - 80, 6, 3),
             fx=grow(350))

        # Scene sub-note (optional formula/assumption line inside bottom of card)
        note = clean(seg.get("note") or "")
        if note:
            draw(start, end, 6, cx, cy + card_h // 2 - 42, theme["muted"], note, 28 if tall else 25, pop)

        pair = seg.get("comparison") or []
        bars = seg.get("bars") or []
        flow_steps = seg.get("flow") or []
        visual = seg.get("visual") or "coin"
        stat = seg.get("stat")

        if visual == "bars" and isinstance(bars, list) and len(bars) >= 2:
            # Multi-bar animated timeline / growth chart
            peak = max(1, *(float(b["value"]) for b in bars))
            n = len(bars)
            plot_w = card_w - (130 if tall else 220)
            plot_h = 340 if tall else 235
            slot = plot_w / n
            bw = min(130 if tall else 120, slot * 0.62)
            base_y = cy + (135 if tall else 115)
            left_x = cx - plot_w / 2
            # Baseline axis
            draw(start, end, 3, left_x, base_y, "2E4A5C", box(plot_w, 4), anchor=7)
            for j, item in enumerate(bars):
                val = float(item["value"])
                h = max(12, round(plot_h * val / peak))
                bx = left_x + j * slot + (slot - bw) / 2
                col = item.get("color") or (accent if j == n - 1 else ("3B6C82" if j < n - 2 else alt))
                delay_ms = min(2200, j * 220)
                anim = rf"\fscy0\t({delay_ms},{delay_ms + 650},\fscy100)"
                draw(start, end, 4, bx + bw / 2, base_y, col, rbox(bw, h, 10), fx=anim, anchor=2)
                val_txt = clean(item.get("display") or format_inr(val))
                draw(start + delay_ms / 1000.0, end, 5, bx + bw / 2, base_y - h - 14,
                     white if j == n - 1 else theme["muted"], val_txt, 30 if tall else 26,
                     r"\fad(180,0)", anchor=2)
                draw(start, end, 5, bx + bw / 2, base_y + 18, theme["muted"],
                     clean(item.get("label", "")), 28 if tall else 24, anchor=8)
            if seg.get("legend"):
                draw(start, end, 5, cx, cy - card_h // 2 + 52, accent, clean(seg["legend"]), 32 if tall else 28, pop)

        elif visual == "flow" and isinstance(flow_steps, list) and len(flow_steps) >= 2:
            # Animated money-flow diagram (nodes connected with arrows)
            n = len(flow_steps)
            if tall:
                step_h = 155
                top_y = cy - (n - 1) * step_h / 2 - 20
                box_w, box_h = 740, 108
                for j, st in enumerate(flow_steps):
                    sy = top_y + j * step_h
                    a = start + min(j * 0.45, (end - start) * 0.45)
                    col = st.get("color") or (accent if j == n - 1 else alt if j == 1 else card_hi)
                    draw(a, end, 4, cx, sy, col if j == n - 1 else card_hi, rbox(box_w, box_h, 22), fx=pop)
                    txt_col = navy if j == n - 1 else white
                    draw(a, end, 5, cx, sy - 12, txt_col, clean(st.get("label", "")), 38, pop)
                    if st.get("value"):
                        draw(a, end, 5, cx, sy + 28, txt_col if j == n - 1 else accent, clean(st["value"]), 34, pop)
                    if j < n - 1:
                        draw(a + 0.15, end, 4, cx, sy + box_h / 2 + 23, accent, "↓", 44, r"\fad(120,0)")
            else:
                gap = 46
                box_w = min(380, (card_w - 140 - gap * (n - 1)) / n)
                box_h = 185
                total_w = n * box_w + (n - 1) * gap
                start_x = cx - total_w / 2 + box_w / 2
                for j, st in enumerate(flow_steps):
                    sx = start_x + j * (box_w + gap)
                    a = start + min(j * 0.45, (end - start) * 0.45)
                    col = st.get("color") or (accent if j == n - 1 else card_hi)
                    draw(a, end, 4, sx, cy - 10, col if j == n - 1 else card_hi, rbox(box_w, box_h, 24), fx=pop)
                    txt_col = navy if j == n - 1 else white
                    draw(a, end, 5, sx, cy - 42, txt_col, wrap_text(clean(st.get("label", "")), 16), 34, pop)
                    if st.get("value"):
                        draw(a, end, 5, sx, cy + 38, txt_col if j == n - 1 else accent, clean(st["value"]), 40, pop)
                    if j < n - 1:
                        draw(a + 0.15, end, 5, sx + box_w / 2 + gap / 2, cy - 10, accent, "→", 48, r"\fad(120,0)")

        elif len(pair) == 2:
            # Comparison cards with proportional bars
            peak = max(1, *(float(item["rupees"]) for item in pair))
            w = 780 if tall else 1200
            for j, item in enumerate(pair):
                a = start + j * min(1.0, (end - start) / 3)
                y = cy - (135 if tall else 95) + j * (225 if tall else 165)
                color = [mint, amber][j]
                if j == 1 and seg.get("highlight_second") == "red":
                    color = slate_red
                draw(a, end, 4, cx - w // 2, y - 34, white, clean(item["label"]), 50 if tall else 44, pop, 4)
                draw(a, end, 4, cx + w // 2, y - 34, color, format_inr(item["rupees"]), 58 if tall else 54, pop, 6)
                draw(a, end, 3, cx - w // 2, y + 20, "1E3645", rbox(w, 46, 12), anchor=7)
                length = round(w * float(item["rupees"]) / peak)
                if length:
                    draw(a, end, 4, cx - w // 2, y + 20, color, rbox(length, 46, 12),
                         fx=grow(800), anchor=7)
            if seg.get("delta_label"):
                draw(start + min(1.2, (end - start) * 0.4), end, 6, cx,
                     cy + (225 if tall else 165), alt, clean(seg["delta_label"]),
                     36 if tall else 32, r"\fad(220,0)")

        elif visual == "stat" and isinstance(stat, dict):
            # Hero stat card (big rupee figure + formula/subtitle)
            draw(start, end, 3, cx, cy - 30, card_hi, rbox(780 if tall else 1080, 290 if tall else 240, 32), fx=pop)
            draw(start, end, 5, cx, cy - 55, accent, clean(stat.get("value", "")), 108 if tall else 116, pop)
            if stat.get("label"):
                draw(start, end, 5, cx, cy + 52, white, wrap_text(clean(stat["label"]), 34 if tall else 46), 36 if tall else 34, pop)

        elif visual == "wallet":
            draw(start, end, 3, cx, cy + 25, "366879", rbox(400, 232, 26), fx=pop)
            for n_idx in range(3):
                a = start + n_idx * 0.35
                x = cx - 108 + n_idx * 108
                drop = rf"\fad(120,0)\move({x},{cy-220},{x},{cy+42},0,820)"
                draw(a, end, 4, x, cy, amber, circle(46), fx=drop)
                draw(a, end, 5, x, cy, navy, "₹", 60, drop)
            draw(start, end, 6, cx, cy + 72, mint, rbox(400, 162, 26), fx=pop)
            draw(start, end, 7, cx + 150, cy + 68, navy, rbox(134, 68, 18), fx=pop)
            draw(start, end, 8, cx + 122, cy + 68, amber, circle(14), fx=pop)

        elif visual == "shield":
            shield = "m 145 0 l 290 58 b 290 198 260 286 145 340 30 286 0 198 0 58 l 145 0"
            draw(start, end, 4, cx, cy - 10, mint, shield, fx=pop)
            draw(start + 0.3, end, 5, cx, cy - 10, navy,
                 "m 0 76 l 23 53 61 90 146 0 170 24 61 138", fx=pop)

        elif visual == "time":
            draw(start, end, 3, cx, cy - 10, accent, circle(168), fx=pop)
            draw(start, end, 4, cx, cy - 10, navy, circle(152), fx=pop)
            for k in range(12):
                theta = k * math.pi / 6
                draw(start, end, 5, cx + round(130 * math.cos(theta)),
                     cy - 10 + round(130 * math.sin(theta)), white, circle(7))
            draw(start, end, 6, cx, cy - 10, white, box(12, 78), fx=r"\frz-65", anchor=2)
            draw(start, end, 7, cx, cy - 10, accent, box(10, 110),
                 fx=rf"\t(0,{round(1000*(end-start))},\frz-360)", anchor=2)
            draw(start, end, 8, cx, cy - 10, accent, circle(14))

        else:
            # Revolving ring of minted tokens around central rupee/question medallion
            radius = 228 if tall else 168
            for k in range(12):
                angle = k * math.pi / 6
                x = cx + round(radius * math.cos(angle))
                y = cy - 10 + round(radius * math.sin(angle))
                spin = rf"\org({cx},{cy - 10})\t(0,{max(1, round(1000*(end-start)))},\frz{int(28*(end-start))})"
                draw(start, end, 3, x, y, accent if k % 3 == 0 else "285063",
                     circle(14 if k % 3 == 0 else 7), fx=spin)
            for layer, (r, color) in enumerate([(132, accent), (120, navy), (112, accent)], 4):
                draw(start, end, layer, cx, cy - 10, color, circle(r), fx=pop)
            symbol = "?" if "?" in headline_raw else "₹"
            draw(start, end, 7, cx, cy - 2, navy, symbol, 168, pop)

        # Beat indicator: dots for <= 10 segments, sleek progress pill for longer lessons
        ind_y = 1320 if tall else 805
        if len(segments) <= 10:
            for j in range(len(segments)):
                draw(start, end, 6, cx + round((j - (len(segments) - 1) / 2) * 38),
                     ind_y, accent if j <= index else "284853", circle(8))
        else:
            pw = 520 if tall else 720
            fill_w = max(14, round(pw * (index + 1) / len(segments)))
            draw(start, end, 5, cx - pw // 2, ind_y - 4, "243E4D", rbox(pw, 10, 5), anchor=7)
            draw(start, end, 6, cx - pw // 2, ind_y - 4, accent, rbox(fill_w, 10, 5), anchor=7)

    return "".join(events)
