"""앱 계산 로직 및 예외 입력값 검증 스크립트."""
import server

rows = server.filter_rows("전체", "전체", "전체", "전체", "전체", False)
res = server.compute_group_stats(rows, 3000, 4.63, 285.25, 0, False)
_, be = server.compute_sensitivity(rows, 3000, 0, False, False)
_, be25 = server.compute_sensitivity(rows, 3000, 0, False, True)

print("=== [1] 서울 전체 기본 조건 (보유 3,000만 / 연 4.63% / 월소득 285.25만) ===")
for k in ("일반월세", "전세", "반전세"):
    s = res[k]
    print(
        f"  {k}: n={s['n']:,} ({s['share_pct']}%) | "
        f"실질={s['cost_med']}만 (단순합산={s['naive_cost']}만) | "
        f"IQR={s['cost_p25']}~{s['cost_p75']}만 | "
        f"25㎡={s['cost_25m2_med']}만 | RIR={s['rir_med']}% | LTV={s['ltv_med']}%"
    )
print(f"  손익분기 금리 — 총액 기준: 연 {be}% / 25㎡ 환산 기준: 연 {be25}%")

print("\n=== [2] 예외 입력값(Edge Case) 테스트 ===")
for label, c, inc in [("cash=0", 0, 285.25), ("income=0", 3000, 0), ("cash=50000", 50000, 285.25)]:
    r_edge = server.compute_group_stats(rows, c, 4.63, inc, 0, False)
    j = r_edge["전세"]
    print(f"  [{label}] OK -> 전세 주거비={j['cost_med']}만, RIR={j['rir_med']}, LTV={j['ltv_med']}%")

print("\n=== [3] 관악구 대표 검증 ===")
g_rows = server.filter_rows("관악구", "전체", "전체", "전체", "전체", False)
g_res = server.compute_group_stats(g_rows, 3000, 4.63, 285.25, 0, False)
print(
    f"  관악구 n={len(g_rows):,}건 | 전세비중={g_res['전세']['share_pct']}% | "
    f"일반월세={g_res['일반월세']['cost_med']}만 | 전세={g_res['전세']['cost_med']}만 | 반전세={g_res['반전세']['cost_med']}만"
)
