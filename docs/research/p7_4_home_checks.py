"""D085　室内の生活音に似た成分と遅い反射を別々に加える数値試験。

合成した帯域別IRから出発する。実際のスイープ録音と逆処理は別試験。
p7-4-home-checks.md の再現手順に従い、D084と同じ波形を照合する。
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np
from p7_4_decay_checks import WIDTHS, reference_time
from scipy.signal import butter, lfilter, sosfilt

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise

RATE = 8_000
FULL = np.arange(8 * RATE) / RATE


@dataclass(frozen=True)
class Case:
    profile: str
    hz: int
    floor_db: int = -82
    duration: float = 4.5

    def band(self) -> tuple[float, float, np.ndarray]:
        center = 1_000 * 10 ** {125: -0.9, 250: -0.6, 500: -0.3, 1000: 0}[self.hz]
        edges = center * 10 ** np.array([-0.15, 0.15])
        sos = butter(3, edges, btype="bandpass", output="sos", fs=RATE)
        return center, edges[1] - edges[0], sos


# 行番号は乱数系列の一部。異なる観測長にも別々の試行を与える。
CASES = (
    *(Case("定常", hz, -91) for hz in (250, 500)),
    *(Case("回転", hz, -72) for hz in (125, 250, 500)),
    *(Case("通過", hz, -74) for hz in (250, 500, 1000)),
    *(Case("短音", hz) for hz in (250, 500)),
    *(Case("共振", hz) for hz in (125, 250)),
    *(Case("二段", hz) for hz in (250, 500)),
    *(Case("短縮", hz, -63, 0.75) for hz in (250, 500)),
    *(Case("遅延", hz) for hz in (125, 250, 500)),
    Case("強反射", 500),
    Case("回転のみ", 250),
    Case("通過のみ", 500),
    *(Case("直接のみ", hz) for hz in (250, 500)),
)


def unit_rms(x: np.ndarray) -> np.ndarray:
    return x / np.sqrt(np.mean(x**2))


def background(case: Case, sos: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """帯域処理した有色雑音のRMSを1として、時間変動や回転音を重ねる。"""
    t = FULL[: round(case.duration * RATE)]
    raw = lfilter([1.0], [1.0, -0.95], rng.normal(size=t.size + RATE))
    noise = unit_rms(sosfilt(sos, raw)[RATE:])
    if case.profile in ("回転", "回転のみ", "共振"):
        # 低周波でゆっくり強弱が変わり、近い二つの成分がうなる。
        freq = case.hz * rng.uniform(0.92, 1.08)
        phase = rng.uniform(0, 2 * np.pi)
        tone = np.sin(2 * np.pi * freq * t + phase)
        tone += 0.65 * np.sin(2 * np.pi * (freq + rng.uniform(2, 8)) * t)
        noise += (1.1 + 0.5 * np.cos(2 * np.pi * 0.6 * t)) * unit_rms(tone)
    if case.profile in ("通過", "通過のみ", "二段", "直接のみ"):
        # 近づいて遠ざかる連続音に似た強度変化。実際の車の録音や音源モデルではない。
        u = (t - rng.uniform(0.1, 3.8)) / rng.uniform(0.12, 0.5)
        noise *= np.sqrt(1 + rng.uniform(5, 30) / (1 + u**2))
    if case.profile == "短音":
        u = (t - rng.uniform(0.42, 0.83)) / rng.uniform(0.03, 0.08)
        noise *= np.sqrt(1 + rng.uniform(2, 6) * np.exp(-(u**2)))
    return noise * 10 ** (case.floor_db / 20)


def room(case: Case, sos: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """無雑音IR。遅れて届く反射や残る共振は雑音側に含めない。"""
    t = FULL
    if case.profile == "直接のみ":
        pulse = np.zeros(t.size)
        pulse[0] = 10
        pulse[:RATE] = sosfilt(sos, pulse[:RATE])
        return pulse
    # 拡散成分の指数包絡を掛ける前のRMSを1にそろえる。
    decay = rng.uniform(0.30, 0.55)
    clean = unit_rms(sosfilt(sos, rng.normal(size=t.size))) * 10 ** (-3 * t / decay)
    # 直接音と初期反射。フィルタ固有の利得によらず合計エネルギーを指定する。
    early = np.zeros(t.size)
    early[0] = 1
    early[rng.choice(np.arange(20, 400), size=6, replace=False)] = rng.uniform(-0.5, 0.5, 6)
    # 直接音と初期反射に対するフィルタの過渡は先頭の1秒で打ち切る。
    early[:RATE] = sosfilt(sos, early[:RATE])
    clean += early * np.sqrt(rng.uniform(0.1, 0.8) * np.sum(clean**2) / np.sum(early**2))

    if case.profile in ("共振", "二段"):
        if case.profile == "共振":
            phase = rng.uniform(0, 2 * np.pi)
            late = np.sin(2 * np.pi * case.hz * rng.uniform(0.9, 1.1) * t + phase)
        else:
            late = sosfilt(sos, rng.normal(size=t.size))
        clean += unit_rms(late) * 10 ** (rng.uniform(-63, -44) / 20 - 3 * t / rng.uniform(1, 2))
    if case.profile in ("遅延", "強反射"):
        # 雑音に紛れるような遅い到来と、明確に強い反射の両極を試す。
        start = round(rng.uniform(0.65, 1.35) * RATE)
        echo = sosfilt(sos, rng.normal(size=t.size - start))
        echo *= 10 ** (-3 * t[:-start] / rng.uniform(0.2, 1.2))
        db = -32 if case.profile == "強反射" else rng.uniform(-78, -61)
        clean[start:] += echo * np.sqrt(10 ** (db / 10) * np.sum(clean**2) / np.sum(echo**2))
    return clean


def simulate(case: Case, seeds: list[np.random.SeedSequence]) -> dict[str, np.ndarray]:
    center, bandwidth, sos = case.band()
    shape = (len(seeds), 3)
    ref = np.full(shape, np.nan)
    times = np.full(shape, np.nan)
    warnings = np.zeros(shape, dtype=bool)
    post = np.full(shape, np.nan)
    change = np.full(shape, np.nan)
    details, reasons, signatures = [], [], []
    for i, seed in enumerate(seeds):
        rng = np.random.Generator(np.random.PCG64(seed))
        observed = background(case, sos, rng)
        if case.profile not in ("回転のみ", "通過のみ"):
            clean = room(case, sos, rng)
            if case.profile != "直接のみ":
                ref[i] = [reference_time(clean, RATE, width) for width in WIDTHS]
            observed += clean[: observed.size]
        signatures.append(sha256(observed.tobytes()).hexdigest())
        power = observed**2
        estimate = estimate_noise(power, RATE, center, bandwidth)
        curve = fit_decay(power, RATE, bandwidth, estimate)
        details.append(estimate.diagnostic.detail if estimate.diagnostic else "")
        reasons.append([f.reason for f in curve.fits])
        for j, fit in enumerate(curve.fits):
            if fit.time_s is not None:
                assert np.isfinite(fit.time_s) and fit.time_s > 0
                times[i, j] = fit.time_s
                warnings[i, j] = bool(fit.warnings or estimate.warnings)
            post[i, j] = fit.post_energy_pct
            change[i, j] = getattr(fit, "post_change_pct", None)

    return dict(
        reference=ref,
        times=times,
        warnings=warnings,
        post=post,
        change=change,
        details=np.array(details),
        reasons=np.array(reasons),
        wave_sha256=np.array(signatures),
    )


def summarize(result: dict[str, np.ndarray], before: Path) -> None:
    """同じ試行の無雑音基準との絶対相対差。未成立例を0秒として集計しない。"""
    with np.load(before, allow_pickle=False) as old:
        for key in ("labels", "wave_sha256", "reference"):
            np.testing.assert_array_equal(result[key], old[key])
        ref = old["reference"]
        previous = old["times"]
        previous_post = old["post"]
        post_reject = np.char.startswith(old["reasons"], "交点より後に響きが残っていると")
    current = result["times"]
    was = np.isfinite(previous)
    now = np.isfinite(current)
    gained = now & ~was
    lost = was & ~now
    control = np.isnan(ref)
    warnings = result["warnings"]
    error = 100 * (current / ref - 1)
    old_error = 100 * (previous / ref - 1)

    print("各行 T20, T30, T60。旧→新（新で注意のある件数）")
    for i, label in enumerate(result["labels"]):
        cells = []
        for j in range(len(WIDTHS)):
            n_warn = np.sum(warnings[i, :, j] & now[i, :, j])
            cells.append(f"{was[i, :, j].sum()}→{now[i, :, j].sum()} ({n_warn})")
        print(f"| {label} | {' | '.join(cells)} |")

    print("両版で算出したが時間が変わった件数", np.sum(now & was & (current != previous)))
    print("旧／新／新規採用の件数、相対差の中央値と5・95百分位、絶対相対差の最大値・5%超・10%超")
    for j, width in enumerate(WIDTHS):
        print(
            f"T{width} 旧・新の対照誤算出",
            np.sum((control & was)[:, :, j]),
            np.sum((control & now)[:, :, j]),
        )
        print(
            "新規採用・うち旧版で交点後の成分が理由・新規採用のうち注意なし・新規保留",
            gained[:, :, j].sum(),
            (gained & post_reject)[:, :, j].sum(),
            (gained & ~warnings)[:, :, j].sum(),
            lost[:, :, j].sum(),
        )
        group = post_reject[:, :, j]
        recovered = group & gained[:, :, j]
        print("旧版で交点後の成分で保留・うち新規採用", group.sum(), recovered.sum())
        if recovered.any():
            percentage = result["post"][:, :, j][recovered]
            change = result["change"][:, :, j][recovered]
            print("新規採用の交点後のエネルギー比の範囲", percentage.min(), percentage.max())
            print("新規採用の補完量置換による最大変化率", change.max())
            # 区間の分類に使うのは、追加検査によって値が変わり得る改訂前の比。
            ratio = previous_post[:, :, j]
            for lo, hi in ((10, 20), (20, 40), (40, np.inf)):
                members = group & (ratio > lo) & (ratio <= hi)
                print(
                    "旧版の比が大きい群の内訳（下端を除く）",
                    lo,
                    hi,
                    members.sum(),
                    (members & recovered).sum(),
                )
        for label, diff, mask in (
            ("旧", old_error, was),
            ("新", error, now),
            ("新規採用", error, gained),
            ("新規保留の旧算出値", old_error, lost),
        ):
            values = diff[:, :, j][(mask & ~control)[:, :, j]]
            if not values.size:
                continue
            median, low, high = np.percentile(values, [50, 5, 95])
            absolute = np.abs(values)
            print(
                f"{label} {values.size} {median:.3f} [{low:.3f}, {high:.3f}] "
                f"{max(absolute):.3f} {(absolute > 5).sum()} {(absolute > 10).sum()}"
            )
    print("基準との相対差が5%超、旧版で交点後の成分以外が原因の新規採用、新規保留の内訳")
    for i, k, j in np.argwhere((abs(error) > 5) | (gained & ~post_reject) | lost):
        print(
            result["labels"][i],
            k + 1,
            WIDTHS[j],
            "新規" if gained[i, k, j] else "保留" if lost[i, k, j] else "継続",
            old_error[i, k, j] if lost[i, k, j] else error[i, k, j],
            "注意" if warnings[i, k, j] else "",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--seed", type=int, choices=(851943, 855029, 859337), default=859337)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--save", type=Path, required=True)
    args = parser.parse_args()
    n = 20 if args.pilot else 100
    sources = np.random.SeedSequence([args.seed, 573, int(args.pilot)]).spawn(len(CASES))
    rows = []
    for case, source in zip(CASES, sources, strict=True):
        result = simulate(case, source.spawn(n))
        rows.append(result)
        counts = np.sum(np.isfinite(result["times"]), axis=0)
        print(case.profile, case.hz, *counts, flush=True)
    result = {k: np.stack([r[k] for r in rows]) for k in rows[0]}
    result["labels"] = np.array([f"{c.profile}・{c.hz} Hz" for c in CASES])
    if args.before:
        summarize(result, args.before)
    with args.save.open("xb") as f:
        np.savez_compressed(f, **result)


if __name__ == "__main__":
    main()
