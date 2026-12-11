"""What makes one photo better than another, beyond focus and faces: colour, contrast, where the subject sits in
the frame, a level horizon, faces cut off at the edge. Then one overall score, a suggested star rating, and a
plain-English report the photographer can read ("subject on a third", "horizon tilted 3°").

The measures follow the computational-aesthetics literature, kept to ones a photographer can check by eye:
- colourfulness: Hasler & Süsstrunk, "Measuring colourfulness in natural images" (2003), opponent-colour statistics;
- contrast: the spread of brightness between the darkest and brightest 2% (Ke, Tang & Jing 2006 use the same idea);
- rule of thirds: distance from the subject to the nearest of the four "power points" (Datta et al. 2006);
- level horizon: the angle of long, nearly horizontal straight lines (Hough transform).
The subject is the people in the photo (their eye line), else where the camera focused, else what stands out
(spectral residual saliency, Hou & Zhang 2007). A frame where nothing stands out on its own (a landscape, a busy
scene) has no single subject and isn't judged on where it sits.

Everything is measured on a copy about 1000 px across and takes a few tens of milliseconds. Nothing leaves the
computer. This file is shared word for word with media-index (aesthetics.py there).
"""
import numpy as np

LOOKS_V = 1  # bump when a measure changes, so old results are measured again

# colourfulness bands from Hasler & Süsstrunk's table: 15 slightly, 33 moderately, 45 averagely, 59 quite, 82 highly
MUTED, MODERATE, GOOD_COLOUR = 15, 33, 59
GREY_SAT = 0.06  # mean HSV saturation below this: a black-and-white photo, judged as one
FLAT, A_LITTLE_FLAT = 0.35, 0.55  # brightness spread (2nd-98th percentile, 0-1)
POWER_POINT = 0.09  # subject this close to a thirds intersection (share of the frame) is "on a third"
CENTRED = 0.08
EDGE = 0.08  # subject closer than this to an edge: "at the very edge"
LEVEL, TILTED = 1.0, 2.5  # degrees
MAX_TILT = 8.0  # more than this is on purpose (a Dutch angle) or not a horizon: not judged
EDGE_CUT = 0.003  # a face box this close to the frame's edge is cut off


def colourfulness(rgb):
    """Hasler & Süsstrunk's M3: about 0 (grey) to 110+ (extremely colourful)."""
    r, g, b = (rgb[..., i].astype(np.float32) for i in range(3))
    rg, yb = r - g, 0.5 * (r + g) - b
    return float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))


def _small(rgb, px):
    import cv2

    h, w = rgb.shape[:2]
    k = px / max(h, w)
    return cv2.resize(rgb, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else rgb


def _median(values, weights):
    order = np.argsort(values)
    cum = np.cumsum(np.asarray(weights, float)[order])
    return float(np.asarray(values, float)[order][np.searchsorted(cum, cum[-1] / 2)])


def tilt(gray):
    """Degrees the camera was rolled (+ clockwise), or None if the photo gives no clear sign. Upright lines (walls,
    door frames, poles, tree trunks) are the surest sign; failing those, a long straight horizon across most of the
    frame (sea, lake). Shorter sloping lines are left alone: hillsides and roads really do slope."""
    import cv2

    h, w = gray.shape
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=60, minLineLength=int(0.15 * min(w, h)), maxLineGap=int(0.01 * w))
    if lines is None:
        return None
    up, up_len, flat, flat_len = [], [], [], []
    for x0, y0, x1, y1 in lines.reshape(-1, 4).astype(float):
        if min(x0, x1) < 3 or max(x0, x1) > w - 4 or min(y0, y1) < 3 or max(y0, y1) > h - 4:
            if x0 == x1 or y0 == y1:
                continue  # the photo's own border (a scan, a frame)
        length = np.hypot(x1 - x0, y1 - y0)
        a = (np.degrees(np.arctan2(y1 - y0, x1 - x0)) + 90) % 180 - 90  # -90..90, 0 = horizontal
        if abs(a) >= 80:  # nearly upright: how far it leans from vertical
            up.append(a - 90 if a > 0 else a + 90)
            up_len.append(length)
        elif abs(a) <= 10 and length >= 0.6 * w:
            flat.append(a)
            flat_len.append(length)
    if len(up) >= 2 and sum(up_len) >= 0.6 * h:
        a = _median(up, up_len)
    elif flat:
        a = _median(flat, flat_len)
    else:
        return None
    return None if abs(a) > MAX_TILT else round(a, 1)


def saliency_subject(rgb):
    """(x, y) fractions of what stands out in the photo (spectral residual saliency, Hou & Zhang 2007), or None if
    nothing stands out from the rest (a landscape, a busy scene)."""
    import cv2

    gray = cv2.cvtColor(cv2.resize(rgb, (64, 64), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float32)
    f = np.fft.fft2(gray)
    log_amp = np.log(np.abs(f) + 1e-6)
    residual = log_amp - cv2.blur(log_amp, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(residual + 1j * np.angle(f)))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 2.5)
    sal /= sal.max() or 1
    ys, xs = np.nonzero(sal >= 0.5)
    if len(xs) < 4:
        return None
    wts = sal[ys, xs]
    fx, fy = (xs + 0.5) / 64, (ys + 0.5) / 64
    if np.sqrt(np.cov(fx, aweights=wts)) > 0.2 or np.sqrt(np.cov(fy, aweights=wts)) > 0.2:
        return None  # what stands out is scattered: no single subject
    return [round(float(np.average(fx, weights=wts)), 3), round(float(np.average(fy, weights=wts)), 3)]


def measure(rgb, faces=(), focus=None):
    """{colour, grey, contrast, tilt, subject, subject_by, cut} for a photo (RGB uint8 array, about 1000 px).
    faces: [x, y, w, h] fractions of the main faces; focus: (x, y) fractions where the camera focused, or None."""
    import cv2

    small = _small(np.ascontiguousarray(rgb), 320)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    grey = float(hsv[..., 1].mean()) / 255 < GREY_SAT
    lum = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    lo, hi = np.percentile(lum, (2, 98))
    gray = cv2.cvtColor(_small(rgb, 640), cv2.COLOR_RGB2GRAY)
    faces = [f for f in faces if f]
    if faces:  # the people's eye line, the bigger faces counting more
        weights = [f[2] * f[3] for f in faces]
        subject = [round(float(np.average([f[0] + f[2] / 2 for f in faces], weights=weights)), 3),
                   round(float(np.average([f[1] + 0.4 * f[3] for f in faces], weights=weights)), 3)]
        by = "faces"
    elif focus:
        subject, by = [round(float(focus[0]), 3), round(float(focus[1]), 3)], "focus"
    else:
        subject = saliency_subject(small)
        by = "stands out" if subject else None
    cut = sum(1 for x, y, w, h in faces if x <= EDGE_CUT or y <= EDGE_CUT or x + w >= 1 - EDGE_CUT or y + h >= 1 - EDGE_CUT)
    return {"v": LOOKS_V, "colour": round(colourfulness(small), 1), "grey": grey, "contrast": round(float(hi - lo) / 255, 3),
            "tilt": tilt(gray), "subject": subject, "subject_by": by, "cut": cut}


def placement(subject):
    """(0-1, note) for where the subject sits: on a third is best, centred is fine, jammed at an edge is weak."""
    if not subject:
        return None, "no single subject"
    x, y = subject
    third = min(np.hypot(x - a, y - b) for a in (1 / 3, 2 / 3) for b in (1 / 3, 2 / 3))
    if min(x, 1 - x, y, 1 - y) < EDGE:
        return 0.35, "subject at the very edge"
    if third <= POWER_POINT:
        return 1.0, "subject on a third"
    if np.hypot(x - 0.5, y - 0.5) <= CENTRED:
        return 0.8, "subject centred"
    return 0.65, "subject between centre and thirds"


# What kind of cull this is changes what matters most. Weights are shares of the score; checks that don't apply to a
# photo (no faces, no horizon) are left out and the rest scaled up.
KINDS = {
    "general":   {"label": "Mixed / not sure", "focus": 38, "eyes": 14, "smile": 7, "exposure": 12, "contrast": 8, "colour": 8, "framing": 8, "level": 5},
    "people":    {"label": "People and events", "focus": 33, "eyes": 18, "smile": 12, "exposure": 10, "contrast": 5, "colour": 6, "framing": 10, "level": 6},
    "portraits": {"label": "Portraits", "focus": 35, "eyes": 20, "smile": 10, "exposure": 10, "contrast": 5, "colour": 5, "framing": 12, "level": 3},
    "action":    {"label": "Sport and action", "focus": 50, "eyes": 6, "smile": 0, "exposure": 14, "contrast": 8, "colour": 6, "framing": 12, "level": 4},
    "scenery":   {"label": "Landscape and travel", "focus": 25, "eyes": 4, "smile": 2, "exposure": 16, "contrast": 15, "colour": 18, "framing": 8, "level": 12},
}
SHOT_TYPES = {"closeup": "Close-ups", "medium": "Medium shots", "wide": "Wide shots", "group": "Groups", "scene": "No people"}


def shot_type(face_boxes):
    """closeup / medium / wide / group / scene from the main faces' boxes ([x, y, w, h] fractions)."""
    if not face_boxes:
        return "scene"
    if len(face_boxes) >= 3:
        return "group"
    tallest = max(b[3] for b in face_boxes)
    return "closeup" if tallest >= 0.22 else "medium" if tallest >= 0.08 else "wide"


def _tone(v):
    return "good" if v >= 0.8 else "ok" if v >= 0.5 else "bad"


def judge(looks, *, problems=(), sharp_score=None, soft=False, faces=0, judged=0, eyes_open=0, smiling=0, kind="general"):
    """{score 0-100, stars 1-5, report: [{k, label, v 0-1, note, tone}]} for one photo. problems are the
    plain-English problems already found (blurry, eyes closed, too dark...); sharp_score is focus compared with
    the shoot (0-100); soft means softer than the best frame of its moment; kind is one of KINDS."""
    problems = list(problems)
    looks = looks or {}
    W = KINDS.get(kind, KINDS["general"])
    rows = []  # (key, label, weight, value 0-1 or None to leave out, note)

    if any(p in problems for p in ("blurry", "faces out of focus")):
        focus, note = 0.05, next(p for p in problems if p in ("blurry", "faces out of focus"))
    else:
        focus = 0.6 if sharp_score is None else 0.35 + 0.65 * sharp_score / 100
        note = "sharp" if focus >= 0.8 else "fairly sharp" if focus >= 0.6 else "soft for this shoot"
        if sharp_score is not None:
            note += f" (sharper than {sharp_score}% of the shoot)"
        if soft:
            focus, note = focus * 0.5, "softer than another frame of this moment"
    people = faces > 0
    rows.append(("focus", "Focus", W["focus"], focus, note))

    if people:
        if judged:
            closed = judged - eyes_open
            rows.append(("eyes", "Eyes", W["eyes"], eyes_open / judged,
                         "eyes open" if not closed and judged == 1 else "everyone's eyes open" if not closed
                         else f"eyes closed ({closed} of {judged})" if judged > 1 else "eyes closed"))
            rows.append(("smile", "Smiles", W["smile"], 0.5 + 0.5 * smiling / judged,
                         "smiling" if judged == 1 and smiling else "not smiling" if judged == 1
                         else f"{smiling} of {judged} smiling"))
        else:
            rows.append(("eyes", "Eyes", W["eyes"], None, "faces too small or turned away to judge"))

    expo = next((p for p in problems if p in ("blown highlights", "too bright", "too dark")), None)
    rows.append(("exposure", "Exposure", W["exposure"], 0.25 if expo else 1.0, expo or "well exposed"))

    c = looks.get("contrast")
    if c is not None:
        v, n = (0.3, "flat, low contrast") if c < FLAT else (0.65, "a little flat") if c < A_LITTLE_FLAT else (1.0, "good contrast")
        rows.append(("contrast", "Contrast", W["contrast"], v, n))

    col = looks.get("colour")
    if col is not None:
        if looks.get("grey"):
            v, n = 0.8, "black and white"
        else:
            v, n = ((0.45, "muted colour") if col < MUTED else (0.7, "moderate colour") if col < MODERATE
                    else (0.9, "good colour") if col < GOOD_COLOUR else (1.0, "vivid colour"))
        rows.append(("colour", "Colour", W["colour"], v, n))

    if looks:
        v, n = placement(looks.get("subject"))
        if people and looks.get("cut"):
            v, n = min(v if v is not None else 1, 0.2), "a face is cut off at the edge" if looks["cut"] == 1 else f"{looks['cut']} faces cut off at the edge"
        rows.append(("framing", "Framing", W["framing"], v, n))
        t = looks.get("tilt")
        if t is not None:
            a = abs(t)
            v, n = (1.0, "level") if a < LEVEL else (0.6, f"looks tilted {a:.1f}°") if a < TILTED else (0.3, f"looks tilted {a:.0f}°")
            rows.append(("level", "Level", W["level"], v, n))

    rows = [r for r in rows if r[2] > 0]
    used = [r for r in rows if r[3] is not None]
    total = sum(r[2] for r in used) or 1
    score = round(100 * sum(r[2] * r[3] for r in used) / total)
    cap = 5  # problems no ranking can make up for
    if focus <= 0.05:
        cap = 1
    elif soft or any(p.startswith("eyes closed") for p in problems):
        cap = 2
    elif expo:
        cap = 3
    # an absolute floor too, so a weak shoot's best frames don't get 5 stars just for being its best
    cap = min(cap, 5 if score >= 70 else 4 if score >= 60 else 3 if score >= 48 else 2)
    report = [{"k": k, "label": label, "v": None if v is None else round(v, 2), "note": note,
               "tone": "ok" if v is None else _tone(v)} for k, label, _, v, note in rows]
    return {"score": score, "stars": cap, "cap": cap, "report": report}


# Stars are shared out across the shoot, so they rank: about the top 10% get 5, the next 20% 4, the next 30% 3,
# the next 25% 2 and the rest 1, never above a photo's own cap (problems, or a low score).
STAR_SHARES = ((5, 0.10), (4, 0.30), (3, 0.60), (2, 0.85))


def share_stars(judged):
    """Set "stars" on every judge() result in a shoot by its rank, within its cap."""
    order = sorted(judged, key=lambda j: -j["score"])
    n = len(order)
    for i, j in enumerate(order):
        rank = i / max(1, n)
        stars = next((s for s, share in STAR_SHARES if rank < share), 1)
        j["stars"] = min(stars, j["cap"])


def rank_group(judged, best=None):
    """Within one moment only its best frame keeps the top stars: the others get at most one star fewer, so ten
    near-identical frames don't all show 4 stars. judged: {key: judge() result}; best: the suggested key, if any."""
    if len(judged) < 2:
        return
    top = best if best in judged else max(judged, key=lambda k: judged[k]["score"])
    limit = max(1, judged[top]["stars"] - 1)
    for k, j in judged.items():
        if k != top:
            j["stars"] = min(j["stars"], limit)
