"""
원자료 3종(서울시 전월세가, KOSIS 가구소득, ECOS 대출금리) 전처리 및 검증 메타데이터 생성 스크립트.
추가 외부 패키지 없이 Python 표준 라이브러리만으로 동작합니다.
"""

import csv
import json
import os
import pickle
from collections import Counter, defaultdict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")

RENT_CSV = os.path.join(DATA_DIR, "서울특별시_전월세가_2025.csv")
INCOME_CSV = os.path.join(DATA_DIR, "가구특성별_소득원천별_가구소득.csv")
RATE_CSV = os.path.join(DATA_DIR, "예금은행_대출금리.csv")

BLDGS = ["단독다가구", "오피스텔", "연립다세대", "아파트"]
BLDG_MAP = {name: i for i, name in enumerate(BLDGS)}

CONTRACTS = ["신규", "갱신", "공란"]
CONTRACT_MAP = {"신규": 0, "갱신": 1, "": 2}

AGE_BANDS = ["신축(2020~)", "준신축(2010~2019)", "구축(~2009)", "미상"]
RTYPES = ["일반월세", "반전세", "전세"]


def parse_income():
    benchmarks = {}
    with open(INCOME_CSV, encoding="cp949", newline="") as f:
        rows = list(csv.reader(f))
    target_keys = {
        "(가구원수) 1인": "single_all",
        "(가구주 연령) 29세 이하": "age_u29",
        "(가구주 연령) 30-39세": "age_30s",
        "(가구주 혼인상태) 미혼": "unmarried",
        "전체": "all_households",
    }
    for r in rows[2:]:
        if len(r) < 4 or r[1].strip() != "경상소득":
            continue
        label = r[0].strip()
        if label in target_keys:
            mean_yr = float(r[2])
            med_yr = float(r[3])
            benchmarks[target_keys[label]] = {
                "label": label,
                "mean_annual": mean_yr,
                "median_annual": med_yr,
                "mean_monthly": round(mean_yr / 12.0, 2),
                "median_monthly": round(med_yr / 12.0, 2),
            }
    return benchmarks


def parse_rates():
    series = []
    with open(RATE_CSV, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    headers = rows[0]
    months = [h.strip() for h in headers[4:]]
    jeonse_row = None
    household_row = None
    for r in rows[1:]:
        if len(r) < 5:
            continue
        item = r[1].strip()
        if item == "전세자금대출":
            jeonse_row = r[4:]
        elif item == "가계대출":
            household_row = r[4:]
    for i, m in enumerate(months):
        series.append(
            {
                "month": m,
                "jeonse_rate": float(jeonse_row[i]) if jeonse_row and i < len(jeonse_row) else None,
                "household_rate": float(household_row[i]) if household_row and i < len(household_row) else None,
            }
        )
    return series


def classify_age(year_str):
    s = year_str.strip()
    if not s or not s.isdigit():
        return 3
    y = int(s)
    if y >= 2020:
        return 0
    if y >= 2010:
        return 1
    if y >= 1900:
        return 2
    return 3


def main():
    print("[1/3] 소득(KOSIS) 및 대출금리(ECOS) 파싱 중...")
    income_benchmarks = parse_income()
    rate_series = parse_rates()

    print("[2/3] 서울특별시 전월세가 원자료(108만 건) 스캔 및 전처리 중...")
    total_raw = 0
    removed_area = 0
    removed_dep = 0
    removed_mismatch = 0
    removed_parse = 0

    gu_set = set()
    raw_records = []
    contract_counts = Counter()
    bldg_counts = Counter()
    year_counts = Counter()
    outlier_counts = Counter()
    samples_by_gu = defaultdict(list)

    with open(RENT_CSV, encoding="cp949", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            total_raw += 1
            try:
                area = float(r["임대면적"])
                dep = float(r["보증금(만원)"].replace(",", ""))
                rent = float(r["임대료(만원)"].replace(",", ""))
            except Exception:
                removed_parse += 1
                continue

            gubun = r["전월세구분"].strip()
            if not (0 < area <= 40):
                removed_area += 1
                continue
            if dep <= 0:
                removed_dep += 1
                continue
            if gubun == "전세" and rent != 0:
                removed_mismatch += 1
                continue
            if gubun == "월세" and rent <= 0:
                removed_mismatch += 1
                continue
            if gubun not in ("전세", "월세"):
                removed_mismatch += 1
                continue

            gu = r["자치구명"].strip()
            bldg = r["건물용도"].strip()
            if bldg not in BLDG_MAP:
                removed_mismatch += 1
                continue

            c_raw = r["신규계약구분"].strip()
            c_id = CONTRACT_MAP.get(c_raw, 2)
            age_id = classify_age(r["건축년도"])

            if gubun == "전세":
                rtype_id = 2
            elif dep > 3000:
                rtype_id = 1
            else:
                rtype_id = 0

            is_out = 0
            if area < 10:
                outlier_counts["area_lt10"] += 1
                is_out = 1
            if rtype_id != 2 and rent <= 5:
                outlier_counts["rent_le5"] += 1
                is_out = 1
            if dep > 150000:
                outlier_counts["dep_gt150k"] += 1
                is_out = 1
            if is_out:
                outlier_counts["any_outlier"] += 1

            gu_set.add(gu)
            bldg_counts[bldg] += 1
            contract_counts[CONTRACTS[c_id]] += 1
            cdate = r["계약일"].strip()
            year_counts[cdate[:4] if len(cdate) >= 4 else "기타"] += 1

            raw_records.append((gu, BLDG_MAP[bldg], c_id, age_id, rtype_id, is_out, area, dep, rent))

            # Store up to 15 diverse samples per gu (5 per rtype) for transparent raw inspection
            bucket = samples_by_gu[(gu, rtype_id)]
            if len(bucket) < 5:
                bucket.append(
                    {
                        "gu": gu,
                        "dong": r["법정동명"].strip(),
                        "bldg_name": r["건물명"].strip() or "(단독/다가구)",
                        "bldg_type": bldg,
                        "build_year": r["건축년도"].strip() or "-",
                        "contract_date": cdate,
                        "contract_type": CONTRACTS[c_id],
                        "rent_type": RTYPES[rtype_id],
                        "area": round(area, 2),
                        "dep": int(dep),
                        "rent": int(rent),
                    }
                )

    gus = sorted(gu_set)
    gu_map = {g: i for i, g in enumerate(gus)}

    # Compact numeric tuples for ultra-fast filtering in server.py
    compact_rows = [
        (gu_map[gu], b_id, c_id, a_id, rt_id, out_f, area, dep, rent)
        for (gu, b_id, c_id, a_id, rt_id, out_f, area, dep, rent) in raw_records
    ]

    flat_samples = []
    for key in sorted(samples_by_gu.keys()):
        flat_samples.extend(samples_by_gu[key])

    meta = {
        "gus": gus,
        "bldgs": BLDGS,
        "contracts": CONTRACTS,
        "age_bands": AGE_BANDS,
        "rtypes": RTYPES,
        "income_benchmarks": income_benchmarks,
        "rate_series": rate_series,
        "audit": {
            "total_raw": total_raw,
            "filtered_total": len(compact_rows),
            "removed_area": removed_area,
            "removed_dep": removed_dep,
            "removed_mismatch": removed_mismatch,
            "removed_parse": removed_parse,
            "bldg_counts": dict(bldg_counts),
            "contract_counts": dict(contract_counts),
            "year_counts": dict(year_counts.most_common(6)),
            "outlier_counts": dict(outlier_counts),
        },
        "samples": flat_samples,
    }

    print("[3/3] 전처리 캐시 저장 중...")
    with open(os.path.join(DATA_DIR, "processed.pkl"), "wb") as f:
        pickle.dump({"gus": gus, "rows": compact_rows}, f, protocol=pickle.HIGHEST_PROTOCOL)
    with open(os.path.join(DATA_DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print(f"완료! 전체 {total_raw:,}건 -> 소형 정제 {len(compact_rows):,}건 저장 완료.")


if __name__ == "__main__":
    main()
