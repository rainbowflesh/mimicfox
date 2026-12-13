# A calculator to calculate the brightness, contrast, and saturation parameters for a given base color (stylish color) and tint combination to achieve target colors
# algorithm made by me using deepseek
#

import numpy as np
from scipy.optimize import minimize_scalar

TESTS = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "cyan": (0, 255, 255),
    "yellow": (255, 255, 0),
    "magenta": (255, 0, 255),
}


def clamp(x, lo=0, hi=255):
    return np.clip(x, lo, hi)


def color_mix(c1, c2, p1=0.5, p2=0.5):
    (r1, g1, b1, a1), (r2, g2, b2, a2) = c1, c2
    p1, p2 = p1 / (p1 + p2), p2 / (p1 + p2)
    return (p1 * r1 + p2 * r2, p1 * g1 + p2 * g2, p1 * b1 + p2 * b2, p1 * a1 + p2 * a2)


def apply_filter(c, b, c0, s):
    """逐阶段 clip，返回 (结果, 每个阶段的 clip 掩码)"""
    x = np.array(c, float)
    clips = {}
    xb = x * b
    x = clamp(xb)
    clips["brightness"] = xb != x
    xc = (x - 127.5) * c0 + 127.5
    x = clamp(xc)
    clips["contrast"] = xc != x
    L = 0.213 * x[0] + 0.715 * x[1] + 0.072 * x[2]
    xs = L + s * (x - L)
    x = clamp(xs)
    clips["saturate"] = xs != x
    return x, clips


def composite(fs, tint):
    tr, tg, tb, ta = tint
    return ta * np.array([tr, tg, tb]) + (1 - ta) * fs


def solve(mica, tint_extra, targets, weights=None):
    tint = color_mix(mica, tint_extra)
    # 阶段 1：仅用白/黑解 b,c
    ta, tr = tint[3], tint[0]
    Fw = (targets["white"] - ta * tr) / (1 - ta)
    Fb = (targets["black"] - ta * tr) / (1 - ta)
    c0 = 1 - Fb / 127.5
    b = ((Fw - 127.5) / c0 + 127.5) / 255
    # 阶段 2：优化 s
    weights = weights or {k: 1 for k in TESTS}

    def loss(s):
        err = 0
        for k, c in TESTS.items():
            if k in ("white", "black"):
                continue
            pred = composite(apply_filter(c, b, c0, s), tint)
            tgt = np.atleast_1d(targets[k])
            err += weights[k] * np.sum((pred - tgt) ** 2)
        return err

    s = minimize_scalar(loss, bounds=(1, 10), method="bounded").x
    # 输出预测
    report = {}
    for k, c in TESTS.items():
        pred = composite(apply_filter(c, b, c0, s), tint)
        report[k] = tuple(np.round(pred, 1))
    return {
        "brightness": round(b, 4),
        "contrast": round(c0, 4),
        "saturate": round(s, 3),
        "predicted": report,
        "loss": loss(s),
    }


def solve_with_clip(mica, tint_extra, targets, weights=None, mix_p=(0.5, 0.5)):
    tint = color_mix(mica, tint_extra, *mix_p)
    ta, tr = tint[3], tint[0]

    # ---- Phase 1: 用端点解 b, c（显式区分线性区 / clip 区）----
    Fw = (targets["white"] - ta * tr) / (1 - ta)
    Fb = (targets["black"] - ta * tr) / (1 - ta)
    c0 = 1 - Fb / 127.5  # c 由 black 唯一确定，b 不影响 F(0)

    Fw_min = 127.5 * (1 - c0)  # b = 0
    Fw_max = 127.5 * (1 + c0)  # b ≥ 1 时的常数上限
    feasible = Fw <= Fw_max + 0.5
    if not feasible:
        raise ValueError(
            f"Tint 不可行: white 需要 F(255)={Fw:.1f}，上限={Fw_max:.1f}。"
            f"请提高 tint alpha 或 c。"
        )

    b_linear = (Fw - 127.5 * (1 - c0)) / (255 * c0)  # 线性区解
    if b_linear <= 1.0 + 1e-9:
        b, zone = b_linear, "linear"  # 精确命中，未 clip
    else:
        # 需要 b ≥ 1，但 Fw < Fw_max，clip 区达不到 Fw
        # 实际是 tint 稍偏，选最近的可行 b
        b, zone = 1.0, "clip_lower"  # 或提示用户

    # ---- Phase 2: 优化 s（apply_filter 内部已含 clip）----
    weights = weights or {k: 1 for k in targets}

    def loss(s):
        return sum(
            weights[k]
            * np.sum(
                (
                    composite(apply_filter(c, b, c0, s)[0], tint)
                    - np.atleast_1d(targets[k])
                )
                ** 2
            )
            for k, c in targets.items()
            if k not in ("white", "black")
        )

    s = minimize_scalar(loss, bounds=(0.5, 10), method="bounded").x

    # ---- 报告：每色的 clip 状态 ----
    report = {}
    for k, c in targets.items():
        fs, clips = apply_filter(
            np.array(
                {
                    "white": (255, 255, 255),
                    "black": (0, 0, 0),
                    "red": (255, 0, 0),
                    "green": (0, 255, 0),
                    "blue": (0, 0, 255),
                    "yellow": (255, 255, 0),
                    "cyan": (0, 255, 255),
                    "magenta": (255, 0, 255),
                }.get(k, c)
            ),
            b,
            c0,
            s,
        )
        pred = composite(fs, tint)
        report[k] = dict(
            pred=tuple(np.round(pred, 1)),
            target=targets[k],
            err=tuple(np.round(pred - np.atleast_1d(targets[k]), 1)),
            clip_channels={
                st: [int(v) for v in np.where(m)[0]]
                for st, m in clips.items()
                if m.any()
            },
        )
    return dict(
        b=round(b, 4),
        c=round(c0, 4),
        s=round(s, 3),
        zone=zone,
        Fw_range=(round(Fw_min, 2), round(Fw_max, 2)),
        Fw_req=round(Fw, 2),
        tint=tuple(round(v, 3) for v in tint),
        report=report,
        loss=loss(s),
    )


# light mode
solve_with_clip(
    mica=(255, 255, 255, 0.7),
    tint_extra=(255, 255, 255, 1),
    targets={
        "white": 247,
        "black": 219,
        "red": (255, 216, 216),
        "green": (207, 255, 207),
        "blue": (218, 218, 255),
        "yellow": (252, 252, 179),
    },
    mix_p=(0.57, 0.43),
)

# dark mode
print(
    solve(
        mica=(14, 14, 14, 0.6),
        tint_extra=(14, 14, 14, 0.6),
        targets={
            "white": 66,
            "black": 30,
            "red": (110, 11, 11),
            "green": (8, 81, 8),
            "blue": (24, 24, 110),
            "cyan": (8, 76, 76),
            "yellow": (69, 69, 8),
            "magenta": (97, 8, 97),
        },
        weights={"red": 3, "magenta": 1, "green": 1, "cyan": 1, "blue": 1, "yellow": 1},
    )
)
