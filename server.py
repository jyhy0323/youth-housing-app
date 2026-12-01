"""
청년 1인 가구 소형 주택 전·월세 실질 주거비 비교 앱 — 로컬 API 서버
Python 표준 라이브러리(http.server, pickle, json)만으로 동작합니다.
실행: python server.py
"""

import json
import os
import pickle
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
STATIC_DIR = os.path.join(BASE_DIR, "static")

PKL_PATH = os.path.join(DATA_DIR, "processed.pkl")
META_PATH = os.path.join(DATA_DIR, "meta.json")

print("전처리 데이터 로딩 중...")
with open(PKL_PATH, "rb") as f:
    _cache = pickle.load(f)
GUS = _cache["gus"]
GU_MAP = {g: i for i, g in enumerate(GUS)}
ROWS = _cache["rows"]

with open(META_PATH, encoding="utf-8") as f:
    META = json.load(f)

BLDG_MAP = {name: i for i, name in enumerate(META["bldgs"])}
CONTRACT_MAP = {name: i for i, name in enumerate(META["contracts"])}
AGE_MAP = {name: i for i, name in enumerate(META["age_bands"])}
RTYPES = META["rtypes"]  # ["일반월세", "반전세", "전세"]

print(f"로딩 완료: {len(ROWS):,}건 ({len(GUS)}개 자치구)")


def pct_sorted(sorted_arr, p):
    n = len(sorted_arr)
    if n == 0:
        return None
    if n == 1:
        return sorted_arr[0]
    idx = (n - 1) * p
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - lo
    return sorted_arr[lo] + (sorted_arr[hi] - sorted_arr[lo]) * frac


def quantiles(arr):
    if not arr:
        return None, None, None
    s = sorted(arr)
    return pct_sorted(s, 0.25), pct_sorted(s, 0.50), pct_sorted(s, 0.75)


def median_val(arr):
    if not arr:
        return None
    s = sorted(arr)
    return pct_sorted(s, 0.50)


def filter_rows(gu, bldg, contract, area_band, age_band, exclude_outliers):
    gu_id = None if gu == "전체" else GU_MAP.get(gu)
    bldg_id = None if bldg == "전체" else BLDG_MAP.get(bldg)
    contract_id = None if contract == "전체" else CONTRACT_MAP.get(contract)
    age_id = None if age_band == "전체" else AGE_MAP.get(age_band)

    area_lo, area_hi = 0.0, 40.0
    if area_band == "10~20㎡":
        area_lo, area_hi = 10.0, 20.0
    elif area_band == "20~33㎡":
        area_lo, area_hi = 20.0, 33.0
    elif area_band == "33~40㎡":
        area_lo, area_hi = 33.0, 40.0

    out = []
    for row in ROWS:
        # (g_id, b_id, c_id, a_id, rt_id, out_f, area, dep, rent)
        if gu_id is not None and row[0] != gu_id:
            continue
        if bldg_id is not None and row[1] != bldg_id:
            continue
        if contract_id is not None and row[2] != contract_id:
            continue
        if age_id is not None and row[3] != age_id:
            continue
        if exclude_outliers and row[5] == 1:
            continue
        area = row[6]
        if area_band != "전체":
            if area_band == "10~20㎡":
                if not (10.0 <= area <= 20.0):
                    continue
            elif area_band == "20~33㎡":
                if not (20.0 < area <= 33.0):
                    continue
            elif area_band == "33~40㎡":
                if not (33.0 < area <= 40.0):
                    continue
        out.append(row)
    return out


def compute_group_stats(rows, cash, rate_pct, income, mgmt_fee, apply_tax_credit):
    rate_m = (rate_pct / 100.0) / 12.0
    rent_mult = 0.85 if apply_tax_credit else 1.0  # 연말정산 월세 세액공제 15% 단순 반영

    buckets = [[], [], []]
    for r in rows:
        buckets[r[4]].append(r)

    total_n = len(rows)
    results = {}

    for rt_id, name in enumerate(RTYPES):
        grp = buckets[rt_id]
        n = len(grp)
        if n == 0:
            results[name] = {
                "n": 0,
                "share_pct": 0.0,
                "med_dep": None,
                "med_rent": None,
                "med_area": None,
                "cost_p25": None,
                "cost_med": None,
                "cost_p75": None,
                "cost_25m2_p25": None,
                "cost_25m2_med": None,
                "cost_25m2_p75": None,
                "rir_med": None,
                "rir_25m2_med": None,
                "ltv_med": None,
                "ltv_over_80_pct": None,
                "needed_cash_for_80": None,
                "naive_cost": None,
                "small_n_warning": True,
            }
            continue

        deps = []
        rents = []
        areas = []
        costs = []
        costs_25 = []
        ltvs = []
        over_80 = 0

        for r in grp:
            area = r[6]
            dep = r[7]
            rent = r[8]
            loan = dep - cash if dep > cash else 0.0
            base_cost = rent * rent_mult + loan * rate_m
            tot_cost = base_cost + mgmt_fee
            c25 = (base_cost / area) * 25.0 + mgmt_fee
            ltv = (loan / dep) * 100.0 if dep > 0 else 0.0
            if ltv > 80.0:
                over_80 += 1

            deps.append(dep)
            rents.append(rent)
            areas.append(area)
            costs.append(tot_cost)
            costs_25.append(c25)
            ltvs.append(ltv)

        med_dep = median_val(deps)
        med_rent = median_val(rents)
        med_area = median_val(areas)
        c25_q, c50_q, c75_q = quantiles(costs)
        s25_q, s50_q, s75_q = quantiles(costs_25)
        med_ltv = median_val(ltvs)

        # 비교용: 기존 단순 합산 방식(보증금 중앙값 + 월세 중앙값)
        naive_loan = med_dep - cash if med_dep > cash else 0.0
        naive_cost = med_rent * rent_mult + naive_loan * rate_m + mgmt_fee

        needed_for_80 = max(0.0, med_dep * 0.20 - cash)
        rir_med = (c50_q / income * 100.0) if income > 0 else None
        rir_25 = (s50_q / income * 100.0) if income > 0 else None

        results[name] = {
            "n": n,
            "share_pct": round(n / total_n * 100.0, 1) if total_n else 0.0,
            "med_dep": round(med_dep, 1),
            "med_rent": round(med_rent, 1),
            "med_area": round(med_area, 1),
            "cost_p25": round(c25_q, 2),
            "cost_med": round(c50_q, 2),
            "cost_p75": round(c75_q, 2),
            "cost_25m2_p25": round(s25_q, 2),
            "cost_25m2_med": round(s50_q, 2),
            "cost_25m2_p75": round(s75_q, 2),
            "rir_med": round(rir_med, 1) if rir_med is not None else None,
            "rir_25m2_med": round(rir_25, 1) if rir_25 is not None else None,
            "ltv_med": round(med_ltv, 1),
            "ltv_over_80_pct": round(over_80 / n * 100.0, 1),
            "needed_cash_for_80": round(needed_for_80, 1),
            "naive_cost": round(naive_cost, 2),
            "small_n_warning": n < 15,
        }

    return results


def compute_sensitivity(rows, cash, mgmt_fee, apply_tax_credit, standardize_25):
    rent_mult = 0.85 if apply_tax_credit else 1.0
    buckets = [[], [], []]
    for r in rows:
        buckets[r[4]].append(r)

    test_rates = [2.0, 2.5, 3.0, 3.5, 3.78, 4.0, 4.5, 4.63, 5.0, 5.5, 6.0, 6.5]

    # 전세(rent=0)는 금리에 정확히 선형 비례하므로 대출금(또는 면적당 대출금) 중앙값을 1회만 계산
    j_grp = buckets[2]
    if j_grp:
        if standardize_25:
            j_base_med = median_val([((r[7] - cash) if r[7] > cash else 0.0) / r[6] * 25.0 for r in j_grp])
        else:
            j_base_med = median_val([(r[7] - cash) if r[7] > cash else 0.0 for r in j_grp])
    else:
        j_base_med = None

    # 일반월세: cash >= 3000이면 모든 행의 loan == 0이므로 1회만 계산
    w_grp = buckets[0]
    w_const = None
    if w_grp and cash >= 3000.0:
        if standardize_25:
            w_const = round(median_val([(r[8] * rent_mult / r[6]) * 25.0 for r in w_grp]) + mgmt_fee, 2)
        else:
            w_const = round(median_val([r[8] * rent_mult for r in w_grp]) + mgmt_fee, 2)

    # 반전세 및 (cash < 3000일 때) 일반월세용 경량 튜플 사전 추출
    b_pairs = []
    for r in buckets[1]:
        loan = r[7] - cash if r[7] > cash else 0.0
        scale = (25.0 / r[6]) if standardize_25 else 1.0
        b_pairs.append((r[8] * rent_mult * scale, loan * scale))

    w_pairs = []
    if w_grp and w_const is None:
        for r in w_grp:
            loan = r[7] - cash if r[7] > cash else 0.0
            scale = (25.0 / r[6]) if standardize_25 else 1.0
            w_pairs.append((r[8] * rent_mult * scale, loan * scale))

    points = []
    for rp in test_rates:
        rm = (rp / 100.0) / 12.0
        pt = {"rate": rp}
        # 일반월세
        if not w_grp:
            pt["일반월세"] = None
        elif w_const is not None:
            pt["일반월세"] = w_const
        else:
            pt["일반월세"] = round(median_val([a + b * rm for a, b in w_pairs]) + mgmt_fee, 2)
        # 반전세
        if not b_pairs:
            pt["반전세"] = None
        else:
            pt["반전세"] = round(median_val([a + b * rm for a, b in b_pairs]) + mgmt_fee, 2)
        # 전세
        pt["전세"] = round(j_base_med * rm + mgmt_fee, 2) if j_base_med is not None else None
        points.append(pt)

    # 전세 vs 일반월세 손익분기 금리 계산 (선형 보간)
    breakeven = None
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        if a["전세"] is None or a["일반월세"] is None or b["전세"] is None or b["일반월세"] is None:
            continue
        da = a["전세"] - a["일반월세"]
        db = b["전세"] - b["일반월세"]
        if da <= 0 <= db and db != da:
            frac = -da / (db - da)
            breakeven = round(a["rate"] + frac * (b["rate"] - a["rate"]), 2)
            break
    return points, breakeven


def compute_districts(bldg, contract, area_band, age_band, exclude_outliers, cash, rate_pct, mgmt_fee, apply_tax_credit):
    all_rows = filter_rows("전체", bldg, contract, area_band, age_band, exclude_outliers)
    rate_m = (rate_pct / 100.0) / 12.0
    rent_mult = 0.85 if apply_tax_credit else 1.0

    # Group by gu_id -> rt_id
    by_gu = [[[], [], []] for _ in range(len(GUS))]
    for r in all_rows:
        by_gu[r[0]][r[4]].append(r)

    out = []
    for gu_id, gu_name in enumerate(GUS):
        g_buckets = by_gu[gu_id]
        tot_n = sum(len(x) for x in g_buckets)
        if tot_n == 0:
            continue
        j_share = round(len(g_buckets[2]) / tot_n * 100.0, 1)

        meds_total = {}
        meds_25 = {}
        for rt_id, name in enumerate(RTYPES):
            grp = g_buckets[rt_id]
            if not grp:
                meds_total[name] = None
                meds_25[name] = None
                continue
            vt = []
            v25 = []
            for r in grp:
                loan = r[7] - cash if r[7] > cash else 0.0
                base = r[8] * rent_mult + loan * rate_m
                vt.append(base + mgmt_fee)
                v25.append((base / r[6]) * 25.0 + mgmt_fee)
            meds_total[name] = round(median_val(vt), 2)
            meds_25[name] = round(median_val(v25), 2)

        valid_tot = [(v, k) for k, v in meds_total.items() if v is not None]
        best_tot = min(valid_tot)[1] if valid_tot else "-"
        valid_25 = [(v, k) for k, v in meds_25.items() if v is not None]
        best_25 = min(valid_25)[1] if valid_25 else "-"

        out.append(
            {
                "gu": gu_name,
                "total_n": tot_n,
                "jeonse_n": len(g_buckets[2]),
                "jeonse_share": j_share,
                "scarcity": j_share < 20.0,
                "wolse_cost": meds_total["일반월세"],
                "banjeonse_cost": meds_total["반전세"],
                "jeonse_cost": meds_total["전세"],
                "wolse_25m2": meds_25["일반월세"],
                "banjeonse_25m2": meds_25["반전세"],
                "jeonse_25m2": meds_25["전세"],
                "best_total": best_tot,
                "best_25m2": best_25,
            }
        )
    out.sort(key=lambda x: (x["jeonse_cost"] if x["jeonse_cost"] is not None else 9999))
    return out


def build_samples(gu, bldg, contract, cash, rate_pct, income, mgmt_fee, apply_tax_credit):
    rate_m = (rate_pct / 100.0) / 12.0
    rent_mult = 0.85 if apply_tax_credit else 1.0
    matched = []
    for s in META["samples"]:
        if gu != "전체" and s["gu"] != gu:
            continue
        if bldg != "전체" and s["bldg_type"] != bldg:
            continue
        if contract != "전체" and s["contract_type"] != contract:
            continue
        loan = max(0.0, s["dep"] - cash)
        interest = loan * rate_m
        tot = s["rent"] * rent_mult + interest + mgmt_fee
        rir = round(tot / income * 100.0, 1) if income > 0 else None
        item = dict(s)
        item["loan"] = round(loan, 1)
        item["interest"] = round(interest, 2)
        item["total_cost"] = round(tot, 2)
        item["rir"] = rir
        matched.append(item)
        if len(matched) >= 15:
            break
    return matched


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Keep console clean

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            index_path = os.path.join(STATIC_DIR, "index.html")
            with open(index_path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/meta":
            self._send_json(
                {
                    "gus": META["gus"],
                    "bldgs": META["bldgs"],
                    "contracts": META["contracts"],
                    "age_bands": META["age_bands"],
                    "rtypes": META["rtypes"],
                    "income_benchmarks": META["income_benchmarks"],
                    "rate_series": META["rate_series"],
                    "audit": META["audit"],
                }
            )
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/api/analyze":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            self._send_json({"error": str(e)}, 400)
            return

        gu = payload.get("gu", "전체")
        bldg = payload.get("bldg", "전체")
        contract = payload.get("contract", "전체")
        area_band = payload.get("area_band", "전체")
        age_band = payload.get("age_band", "전체")
        exclude_outliers = bool(payload.get("exclude_outliers", False))

        cash = max(0.0, float(payload.get("cash", 3000)))
        rate = max(0.0, min(20.0, float(payload.get("rate", 4.63))))
        income = max(0.0, float(payload.get("income", 285.25)))
        mgmt_fee = max(0.0, float(payload.get("mgmt_fee", 0)))
        apply_tax_credit = bool(payload.get("apply_tax_credit", False))
        standardize_25 = bool(payload.get("standardize_25", False))
        include_districts = bool(payload.get("include_districts", True))

        filtered = filter_rows(gu, bldg, contract, area_band, age_band, exclude_outliers)
        summary = compute_group_stats(filtered, cash, rate, income, mgmt_fee, apply_tax_credit)
        sens_points, breakeven = compute_sensitivity(filtered, cash, mgmt_fee, apply_tax_credit, standardize_25)

        # Build decision summary
        metric_key = "cost_25m2_med" if standardize_25 else "cost_med"
        valid = [(summary[k][metric_key], k) for k in RTYPES if summary[k][metric_key] is not None]
        valid.sort()
        best_type = valid[0][1] if valid else None
        best_cost = valid[0][0] if valid else None

        valid_tot = sorted([(summary[k]["cost_med"], k) for k in RTYPES if summary[k]["cost_med"] is not None])
        valid_25 = sorted([(summary[k]["cost_25m2_med"], k) for k in RTYPES if summary[k]["cost_25m2_med"] is not None])

        j_info = summary["전세"]
        jeonse_scarcity = j_info["share_pct"] < 20.0
        jeonse_ltv_exceeded = (j_info["ltv_med"] is not None) and (j_info["ltv_med"] > 80.0)

        districts = (
            compute_districts(bldg, contract, area_band, age_band, exclude_outliers, cash, rate, mgmt_fee, apply_tax_credit)
            if include_districts
            else []
        )
        samples = build_samples(gu, bldg, contract, cash, rate, income, mgmt_fee, apply_tax_credit)

        self._send_json(
            {
                "filtered_n": len(filtered),
                "summary": summary,
                "decision": {
                    "mode": "25m2" if standardize_25 else "total",
                    "best_type": best_type,
                    "best_cost": best_cost,
                    "best_total": valid_tot[0][1] if valid_tot else None,
                    "best_25m2": valid_25[0][1] if valid_25 else None,
                    "rank_reversed_by_area": bool(valid_tot and valid_25 and valid_tot[0][1] != valid_25[0][1]),
                    "jeonse_scarcity": jeonse_scarcity,
                    "jeonse_ltv_exceeded": jeonse_ltv_exceeded,
                    "breakeven_rate": breakeven,
                },
                "sensitivity": sens_points,
                "districts": districts,
                "samples": samples,
            }
        )


def main():
    port = int(os.environ.get("PORT", "8501"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"\n====================================================")
    print(f" 청년 1인 가구 전·월세 주거비 비교 앱 실행 중")
    print(f" 접속 주소: {url}")
    print(f" 종료하려면 Ctrl+C 를 누르세요.")
    print(f"====================================================\n")
    if "--no-browser" not in sys.argv:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
        server.server_close()


if __name__ == "__main__":
    main()
