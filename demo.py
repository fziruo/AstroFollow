"""Offline examples. Read only the supplied synthetic scenarios and handwritten replies."""
import argparse
from pathlib import Path
import sys

from astrofollow import __version__, metrics, replay, verify
from astrofollow.benchmark import check_suite
from astrofollow.exchange import parse, read

SAMPLES = Path(__file__).resolve().parent / "examples"


def example(scene_file, reply_file, title, en):
    scene = read(SAMPLES / scene_file)
    lines = (SAMPLES / reply_file).read_text(encoding="utf-8").splitlines()
    result = replay(scene, map(parse, lines))
    verify(scene, result)
    m = metrics(scene, result)
    print(f"\n{title}  |  {reply_file}")
    if en:
        print(f"  Visits {m['completed_visits']}/{m['requested_visits']}    "
              f"Products delivered {m['delivered']}/{m['generated']}    "
              f"On time {m['on_time']}/{m['generated']}    Audit and replay passed")
        if m["unobserved"]:
            print("  Unobserved  " + ", ".join(m["unobserved"]))
        for p in result["products"]:
            print(f"  {p['id']:<12} created {p['created_ms']/1000:4g} s    "
                  f"delivered {p['delivered_ms']/1000:4g} s    due {p['deadline_ms']/1000:4g} s")
        return
    print(f"  完成访问 {m['completed_visits']}/{m['requested_visits']}    "
          f"交付产品 {m['delivered']}/{m['generated']}    按时 {m['on_time']}/{m['generated']}    "
          f"独立核验与精确回放通过")
    if m["unobserved"]:
        print("  未观测请求  " + ", ".join(m["unobserved"]))
    for p in result["products"]:
        due = p["deadline_ms"]
        stamp = p["delivered_ms"]
        status = "未送达" if stamp is None else "按时" if stamp <= due else "逾期"
        arrival = "  --" if stamp is None else f"{stamp/1000:4g}"
        print(f"  {p['id']:<12} 生成 {p['created_ms']/1000:4g} s    "
              f"送达 {arrival} s    截止 {due/1000:4g} s    {status}")


def coverage(en):
    cases = check_suite(SAMPLES.parent / "benchmarks" / "coverage-v1")["cases"]
    print("\nWide field 01  |  Two exposures, five targets" if en else
          "\n大视场 01  |  两次曝光，五个目标")
    for name in ("early", "revisit"):
        m = cases[name]["extensions"]["fields"]
        print(f"  {name:<10} " + ("targets complete " if en else "完成目标 ") +
              f"{m['completed_targets']}/{m['targets']}    " +
              ("on-time target visits " if en else "按时交付的目标访问 ") +
              f"{m['on_time_visits']}/{m['requested_visits']}")
    print("\nLocalization 01  |  Revised map, two overlapping fields" if en else
          "\n引力波 01  |  新定位图与视场重叠")
    for name in ("side", "east"):
        m = cases[name]["extensions"]["gw"]
        print(f"  {name:<10} " + ("covered " if en else "已曝光覆盖 ") +
              f"{m['covered_probability']:.0%}    " +
              ("delivered on time " if en else "按时交付覆盖 ") +
              f"{m['on_time_probability']:.0%}")
    print("All four coverage traces verified." if en else "四条扩展基准记录核验通过。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=["en", "zh"], default="zh")
    en = parser.parse_args().lang == "en"
    if not en and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(f"AstroFollow {__version__}   " + ("Time-domain follow-up" if en else "时域天文观测与数据交付仿真"))
    print("Synthetic fixtures. All times are relative to each epoch." if en else
          "合成输入与固定答复记录。时间从各场景起点计算。")
    example("survey.json", "first.jsonl", "Resume BURST and compress WATCH" if en else
            "记录一  先续传 BURST，同时压缩 WATCH", en)
    example("survey.json", "second.jsonl", "Send WATCH first" if en else
            "记录二  先传 WATCH 原始产品", en)
    print("\nWATCH.1.A now meets its deadline at 14 s, with identical exposures." if en else
          "\n两次曝光安排相同。WATCH.1.A 的交付从第 15 秒提前到第 14 秒，恰好按时。")
    example("orbit-prepared.json", "orbit.jsonl", "Two spacecraft, one receiver" if en else
            "轨道样例  双星同步曝光，分时使用同一地面站", en)
    suite = check_suite(SAMPLES.parent / "benchmarks" / "v1")
    print("\nFollow-up 01  |  6 spacecraft, 12 requests, 2 h" if en else
          "\n公开基准 Follow-up 01  |  6 颗卫星，12 条请求，2 小时")
    for name, m in suite["cases"].items():
        print(f"  {name:<10} " + (f"visits {m['completed_visits']}/{m['requested_visits']}   on time "
              if en else f"完成访问 {m['completed_visits']}/{m['requested_visits']}    按时交付 ") +
              f"{m['on_time']}/{m['generated']}")
    print("All three benchmark traces verified." if en else "三组基准的场景、动作和结果核验通过。")
    coverage(en)


if __name__ == "__main__":
    main()
