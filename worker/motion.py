"""Finance storyboard rendered with libass vector paths and timed typography."""
import math
from bisect import bisect_left
from itertools import accumulate


def clean(text):
    return " ".join(str(text).translate(str.maketrans("", "", "{}\\")).split())


def timestamp(t):
    cs = round(t * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def box(w, h):
    return f"m 0 0 l {w} 0 {w} {h} 0 {h}"


def circle(r):
    k = round(r * .5523)
    d = 2*r
    return (f"m {r} 0 b {r+k} 0 {d} {r-k} {d} {r} {d} {r+k} {r+k} {d} {r} {d} "
            f"{r-k} {d} 0 {r+k} 0 {r} 0 {r-k} {r-k} 0 {r} 0")


def storyboard(phrases, segments, width, height, duration):
    """Map spoken segment boundaries onto caption word counts, including pauses."""
    events = []
    cx = width // 2
    tall = height > width
    cy = 840 if tall else 510
    mint, amber, white, navy = "64F5C1", "FFCA63", "F3F7FF", "102835"

    def draw(start, end, layer, x, y, color, body, size=0, fx="", anchor=5):
        if end <= start:
            return
        position = "" if r"\move" in fx else rf"\pos({x},{y})"
        tags = rf"\an{anchor}{position}\bord0\shad0\1c&H{color[4:]}{color[2:4]}{color[:2]}&"
        tags += rf"\fs{size}" if size else r"\p1"
        events.append(f"Dialogue: {layer},{timestamp(start)},{timestamp(end)},Caption,,0,0,0,,"
                      f"{{{tags}{fx}}}{body}\n")

    def grow(ms):
        return rf"\fscx0\t(0,{ms},\fscx100)"

    top = 185 if tall else 65
    draw(0, duration, 1, cx, top, mint, "पैशांची शाळा", 46)
    draw(0, duration, 0, 80, top+50, "23414C", box(width-160, 7), anchor=7)
    draw(0, duration, 1, 80, top+50, mint, box(width-160, 7),
         fx=grow(round(duration*1000)), anchor=7)

    for phrase in phrases:
        text = clean(phrase["text"])
        start, end = float(phrase["start"]), float(phrase["end"])
        words = text.split()
        for i in range(0, len(words), 5):
            part = " ".join(words[i:i+5])
            a = start + (end-start)*i/len(words)
            b = min(end, start + (end-start)*(i+5)/len(words))
            draw(a, b, 7, cx, 1350 if tall else 907, white, part, 68 if tall else 76,
                 r"\fad(65,45)\fscy90\t(0,130,\fscy100)")

    segments = segments or [{"headline": "पैशांचा हिशोब", "text_marathi": " "}]
    counts = list(accumulate(len(p["text"].split()) for p in phrases))
    weights = [max(1, len(s["text_marathi"].split())) for s in segments]
    bounds = [0]
    for n in list(accumulate(weights))[:-1]:
        fraction = n/sum(weights)
        idx = bisect_left(counts, fraction*counts[-1]) + 1 if counts else 0
        t = float(phrases[idx]["start"]) if idx < len(phrases) else duration*fraction
        bounds.append(min(duration, max(bounds[-1], t)))
    bounds.append(duration)

    for index, seg in enumerate(segments):
        start, end = bounds[index:index+2]
        headline = clean(seg.get("headline") or "पैशांचा हिशोब")
        accent = mint if index % 2 == 0 else amber
        pop = r"\fad(120,100)\fscx80\fscy80\t(0,230,\fscx105\fscy105)\t(230,350,\fscx100\fscy100)"
        draw(start, end, 4, cx, 405 if tall else 231, white, headline,
             91 if tall else 100, pop)
        pair = seg.get("comparison") or []
        if len(pair) == 2:
            peak = max(1, *(item["rupees"] for item in pair))
            w = 800 if tall else 1100
            for j, item in enumerate(pair):
                a = start + j * min(1.4, (end-start)/3)
                y = cy-115+j*220
                color = [mint, amber][j]
                draw(a, end, 3, cx-w//2, y, white, clean(item["label"]), 60, pop, 4)
                draw(a, end, 3, cx+w//2, y, color, f'₹{item["rupees"]:,}', 68, pop, 6)
                draw(a, end, 1, cx-w//2, y+55, navy, box(w, 46), anchor=7)
                length = round(w*item["rupees"]/peak)
                if length:
                    draw(a, end, 2, cx-w//2, y+55, color, box(length, 46),
                         fx=grow(850), anchor=7)
        elif seg.get("visual") == "wallet":
            # Three staggered deposits fall behind the front pocket.
            draw(start, end, 1, cx, cy+25, "366879", box(390, 228), fx=pop)
            for n in range(3):
                a = start + n * .35
                x = cx - 104 + n*104
                drop = rf"\fad(120,0)\move({x},{cy-210},{x},{cy+45},0,850)"
                draw(a, end, 2, x, cy, amber, circle(45), fx=drop)
                draw(a, end, 3, x, cy, navy, "₹", 62, drop)
            draw(start, end, 4, cx, cy+69, mint, box(390, 160), fx=pop)
            draw(start, end, 5, cx+150, cy+64, navy, box(130, 66), fx=pop)
            draw(start, end, 6, cx+123, cy+64, amber, circle(13), fx=pop)
        elif seg.get("visual") == "shield":
            shield = "m 145 0 l 290 58 b 290 198 260 286 145 340 30 286 0 198 0 58 l 145 0"
            draw(start, end, 2, cx, cy, mint, shield, fx=pop)
            draw(start+.3, end, 3, cx, cy, navy,
                 "m 0 76 l 23 53 61 90 146 0 170 24 61 138", fx=pop)
        elif seg.get("visual") == "time":
            draw(start, end, 1, cx, cy, accent, circle(164), fx=pop)
            draw(start, end, 2, cx, cy, navy, circle(150), fx=pop)
            for k in range(12):
                theta = k * math.pi/6
                draw(start, end, 3, cx+round(129*math.cos(theta)), cy+round(129*math.sin(theta)),
                     white, circle(7))
            draw(start, end, 4, cx, cy, white, box(12, 78), fx=r"\frz-65", anchor=2)
            draw(start, end, 5, cx, cy, accent, box(10, 108),
                 fx=rf"\t(0,{round(1000*(end-start))},\frz-360)", anchor=2)
            draw(start, end, 6, cx, cy, accent, circle(14))
        else:
            # A revolving ring of minted tokens around a spring-loaded central coin.
            radius = 228 if tall else 175
            for k in range(12):
                angle = k*math.pi/6
                x, y = cx+round(radius*math.cos(angle)), cy+round(radius*math.sin(angle))
                spin = rf"\org({cx},{cy})\t(0,{max(1,round(1000*(end-start)))},\frz{int(24*(end-start))})"
                draw(start, end, 1, x, y, accent if k%3 == 0 else "285063",
                     circle(14 if k%3 == 0 else 7), fx=spin)
            for layer, (r, color) in enumerate([(132, accent), (122, navy), (114, accent)], 2):
                draw(start, end, layer, cx, cy, color, circle(r), fx=pop)
            symbol = "?" if "?" in headline else "₹"
            draw(start, end, 5, cx, cy+10, navy, symbol, 180, pop)
        # One marker per narration beat.
        for j in range(len(segments)):
            draw(start, end, 2, cx+round((j-(len(segments)-1)/2)*38),
                 1150 if tall else 785, accent if j <= index else "284853", circle(8))
    return "".join(events)
