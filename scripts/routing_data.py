from __future__ import annotations

HK_BOUNDING_BOX = {
    "min_lat": 22.20,
    "max_lat": 22.53,
    "min_lng": 113.90,
    "max_lng": 114.30,
}

HOSPITAL_LOCATIONS = {
    "Alice Ho Miu Ling Nethersole Hospital": {
        "lat": 22.4489,
        "lng": 114.1642,
        "district": "Tai Po",
        "nameZh": "那打素醫院",
    },
    "Caritas Medical Centre": {
        "lat": 22.3397,
        "lng": 114.1398,
        "district": "Sham Shui Po",
        "nameZh": "明愛醫院",
    },
    "Kwong Wah Hospital": {
        "lat": 22.3242,
        "lng": 114.1733,
        "district": "Mong Kok",
        "nameZh": "廣華醫院",
    },
    "North District Hospital": {
        "lat": 22.5075,
        "lng": 114.1200,
        "district": "Sheung Shui",
        "nameZh": "北區醫院",
    },
    "North Lantau Hospital": {
        "lat": 22.2879,
        "lng": 113.9444,
        "district": "Tung Chung",
        "nameZh": "北大嶼山醫院",
    },
    "Pamela Youde Nethersole Eastern Hospital": {
        "lat": 22.2649,
        "lng": 114.2391,
        "district": "Chai Wan",
        "nameZh": "東區尤德夫人那打素醫院",
    },
    "Pok Oi Hospital": {
        "lat": 22.4404,
        "lng": 114.0156,
        "district": "Yuen Long",
        "nameZh": "博愛醫院",
    },
    "Prince of Wales Hospital": {
        "lat": 22.3820,
        "lng": 114.2044,
        "district": "Sha Tin",
        "nameZh": "威爾斯親王醫院",
    },
    "Princess Margaret Hospital": {
        "lat": 22.3435,
        "lng": 114.1354,
        "district": "Kwai Chung",
        "nameZh": "瑪嘉烈醫院",
    },
    "Queen Elizabeth Hospital": {
        "lat": 22.3097,
        "lng": 114.1747,
        "district": "Yau Ma Tei",
        "nameZh": "伊利沙伯醫院",
    },
    "Queen Mary Hospital": {
        "lat": 22.2693,
        "lng": 114.1295,
        "district": "Pok Fu Lam",
        "nameZh": "瑪麗醫院",
    },
    "Ruttonjee Hospital": {
        "lat": 22.2758,
        "lng": 114.1826,
        "district": "Wan Chai",
        "nameZh": "律敦治醫院",
    },
    "St John Hospital": {
        "lat": 22.2097,
        "lng": 114.0289,
        "district": "Cheung Chau",
        "nameZh": "聖約翰醫院",
    },
    "Tin Shui Wai Hospital": {
        "lat": 22.4600,
        "lng": 114.0035,
        "district": "Tin Shui Wai",
        "nameZh": "天水圍醫院",
    },
    "Tseung Kwan O Hospital": {
        "lat": 22.3117,
        "lng": 114.2661,
        "district": "Tseung Kwan O",
        "nameZh": "將軍澳醫院",
    },
    "Tuen Mun Hospital": {
        "lat": 22.3940,
        "lng": 113.9726,
        "district": "Tuen Mun",
        "nameZh": "屯門醫院",
    },
    "United Christian Hospital": {
        "lat": 22.3229,
        "lng": 114.2262,
        "district": "Kwun Tong",
        "nameZh": "基督教聯合醫院",
    },
    "Yan Chai Hospital": {
        "lat": 22.3698,
        "lng": 114.1143,
        "district": "Tsuen Wan",
        "nameZh": "仁濟醫院",
    },
}

FALLBACK_HOSPITAL_PRESSURE = {
    "Alice Ho Miu Ling Nethersole Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 48.0,
        "predicted_pressure_score_1h": 62.0,
        "predicted_pressure_score_3h": 54.0,
    },
    "Caritas Medical Centre": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "moderate",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 52.0,
        "predicted_pressure_score_1h": 58.0,
        "predicted_pressure_score_3h": 50.0,
    },
    "Kwong Wah Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 76.0,
        "predicted_pressure_score_1h": 82.0,
        "predicted_pressure_score_3h": 79.0,
    },
    "North District Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 80.0,
        "predicted_pressure_score_1h": 78.0,
        "predicted_pressure_score_3h": 74.0,
    },
    "North Lantau Hospital": {
        "current_pressure_state": "low",
        "predicted_pressure_state_1h": "moderate",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 26.0,
        "predicted_pressure_score_1h": 34.0,
        "predicted_pressure_score_3h": 38.0,
    },
    "Pamela Youde Nethersole Eastern Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "critical",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 78.0,
        "predicted_pressure_score_1h": 90.0,
        "predicted_pressure_score_3h": 81.0,
    },
    "Pok Oi Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 58.0,
        "predicted_pressure_score_1h": 66.0,
        "predicted_pressure_score_3h": 60.0,
    },
    "Prince of Wales Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 72.0,
        "predicted_pressure_score_1h": 79.0,
        "predicted_pressure_score_3h": 76.0,
    },
    "Princess Margaret Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 74.0,
        "predicted_pressure_score_1h": 81.0,
        "predicted_pressure_score_3h": 77.0,
    },
    "Queen Elizabeth Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "critical",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 75.0,
        "predicted_pressure_score_1h": 88.0,
        "predicted_pressure_score_3h": 80.0,
    },
    "Queen Mary Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 60.0,
        "predicted_pressure_score_1h": 70.0,
        "predicted_pressure_score_3h": 63.0,
    },
    "Ruttonjee Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "moderate",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 46.0,
        "predicted_pressure_score_1h": 55.0,
        "predicted_pressure_score_3h": 49.0,
    },
    "St John Hospital": {
        "current_pressure_state": "low",
        "predicted_pressure_state_1h": "low",
        "predicted_pressure_state_3h": "low",
        "current_pressure_score": 18.0,
        "predicted_pressure_score_1h": 22.0,
        "predicted_pressure_score_3h": 20.0,
    },
    "Tin Shui Wai Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 54.0,
        "predicted_pressure_score_1h": 63.0,
        "predicted_pressure_score_3h": 57.0,
    },
    "Tseung Kwan O Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 59.0,
        "predicted_pressure_score_1h": 68.0,
        "predicted_pressure_score_3h": 62.0,
    },
    "Tuen Mun Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "critical",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 81.0,
        "predicted_pressure_score_1h": 92.0,
        "predicted_pressure_score_3h": 84.0,
    },
    "United Christian Hospital": {
        "current_pressure_state": "high",
        "predicted_pressure_state_1h": "high",
        "predicted_pressure_state_3h": "high",
        "current_pressure_score": 73.0,
        "predicted_pressure_score_1h": 80.0,
        "predicted_pressure_score_3h": 76.0,
    },
    "Yan Chai Hospital": {
        "current_pressure_state": "moderate",
        "predicted_pressure_state_1h": "moderate",
        "predicted_pressure_state_3h": "moderate",
        "current_pressure_score": 51.0,
        "predicted_pressure_score_1h": 57.0,
        "predicted_pressure_score_3h": 53.0,
    },
}


def hospital_coordinate_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for hospital, values in sorted(HOSPITAL_LOCATIONS.items()):
        rows.append(
            {
                "hospital": hospital,
                "lat": values["lat"],
                "lng": values["lng"],
                "district": values["district"],
                "nameZh": values["nameZh"],
            }
        )
    return rows
