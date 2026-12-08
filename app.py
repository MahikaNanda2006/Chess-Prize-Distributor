import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import pandas as pd
import requests
import streamlit as st

CONFIG_PATH = Path("prize_config.json")


def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def normalize_standings_df(df: pd.DataFrame) -> pd.DataFrame:
    """Normalizes columns and derives boolean flags from either Excel or HTML table."""
    df.columns = [str(c).strip() for c in df.columns]

    # Filter out non-player rows (headers/footers)
    df = df[pd.to_numeric(df["Rk."], errors="coerce").notna()].copy()
    df["Rk."] = df["Rk."].astype(int)
    df["SNo"] = pd.to_numeric(df.get("SNo", 0), errors="coerce").fillna(0).astype(int)
    df["Rtg"] = pd.to_numeric(df.get("Rtg", 0), errors="coerce").fillna(0).astype(int)
    df["Typ"] = df["Typ"].fillna("").astype(str).str.strip().str.upper() if "Typ" in df.columns else ""
    df["sex"] = df["sex"].fillna("").astype(str).str.strip().str.lower() if "sex" in df.columns else ""
    df["Gr"] = df["Gr"].fillna("").astype(str).str.strip() if "Gr" in df.columns else ""
    df["Name"] = df["Name"].fillna("").astype(str).str.strip()

    # Clean 'nan' strings that sometimes appear from HTML parsing
    for col in ["Typ", "sex", "Gr"]:
        df[col] = df[col].replace({"NAN": "", "nan": "", "NONE": "", "none": ""})

    # Derive normalized boolean flags
    df["is_female"] = (df["sex"] == "w") | (df["Typ"].str.startswith("F"))
    df["is_veteran"] = df["Typ"].str.startswith("S")
    youth_tags = {"U07", "U09", "U11", "U13", "U15", "F07", "F09", "F11", "F13", "F15"}
    df["is_youth"] = df["Typ"].isin(youth_tags)
    df["is_diff_abled"] = False  # Populated via UI checklist

    return df.sort_values("Rk.").reset_index(drop=True)


def parse_chess_results_excel(uploaded_file) -> pd.DataFrame:
    """Reads a Chess-Results Excel export."""
    raw = pd.read_excel(uploaded_file, header=None)
    header_matches = raw[raw.iloc[:, 0].astype(str).str.strip() == "Rk."].index
    if len(header_matches) == 0:
        raise ValueError("Could not find 'Rk.' header row in the uploaded Excel file.")

    header_idx = header_matches[0]
    uploaded_file.seek(0)
    df = pd.read_excel(uploaded_file, skiprows=header_idx)
    return normalize_standings_df(df)


@st.cache_data(show_spinner=False, ttl=300)
def fetch_chess_results_url(url: str) -> pd.DataFrame:
    """Fetches final standings directly from a Chess-Results URL."""
    parsed = urlparse(url.strip())
    if "chess-results.com" not in parsed.netloc.lower():
        raise ValueError("Please enter a valid chess-results.com tournament URL.")

    # Ensure zeilen=99999 and art=1 (Standings) are present so all rows load on one page
    query = parse_qs(parsed.query)
    query["zeilen"] = ["99999"]
    if "art" not in query:
        query["art"] = ["1"]

    full_url = urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }
    resp = requests.get(full_url, headers=headers, timeout=20)
    resp.raise_for_status()

    tables = pd.read_html(io.StringIO(resp.text))
    target_df = None

    for tbl in tables:
        # Handle tables where row 0 is the actual header
        if "Rk." in [str(c).strip() for c in tbl.columns]:
            target_df = tbl
            break
        if len(tbl) > 0 and "Rk." in [str(v).strip() for v in tbl.iloc[0].values]:
            tbl.columns = [str(v).strip() for v in tbl.iloc[0].values]
            target_df = tbl.iloc[1:].reset_index(drop=True)
            break

    if target_df is None:
        raise ValueError(
            "Could not find the standings table ('Rk.' column) on that page. "
            "Make sure the link points to the Final Ranking / Standings view (art=1)."
        )

    return normalize_standings_df(target_df)


def is_eligible(player: pd.Series, rule: dict) -> bool:
    """Evaluates whether a player satisfies a category's eligibility filter."""
    ftype = rule.get("type", "all")

    if ftype == "all":
        return True
    if ftype == "unrated":
        return player["Rtg"] == 0
    if ftype == "rating_range":
        return rule["min"] <= player["Rtg"] <= rule["max"]
    if ftype == "female_senior_open":
        return bool(player["is_female"]) and not bool(player["is_youth"])
    if ftype == "veteran_female":
        return bool(player["is_female"]) and bool(player["is_veteran"])
    if ftype == "veteran_men":
        return (not bool(player["is_female"])) and bool(player["is_veteran"])
    if ftype == "veteran_all":
        return bool(player["is_veteran"])
    if ftype == "differently_abled":
        return bool(player["is_diff_abled"])
    if ftype == "age_gender":
        return player["Typ"] == rule.get("typ", "")

    return False


def allocate_cash(df: pd.DataFrame, cash_categories: list) -> list:
    """Assigns at most ONE cash prize per player, maximizing cash value."""
    slots = []
    for cat in cash_categories:
        rank_in_cat = 1
        for tier in cat["tiers"]:
            for _ in range(int(tier["count"])):
                slots.append({
                    "category": cat["name"],
                    "category_rank": rank_in_cat,
                    "priority": cat.get("priority", 99),
                    "filter": cat["filter"],
                    "amount": int(tier["amount"]),
                })
                rank_in_cat += 1

    slots.sort(key=lambda s: (-s["amount"], s["priority"], s["category_rank"]))

    assigned_ranks = set()
    results = []

    for slot in slots:
        winner = None
        for _, player in df.iterrows():
            if player["Rk."] in assigned_ranks:
                continue
            if is_eligible(player, slot["filter"]):
                winner = player
                break

        if winner is not None:
            assigned_ranks.add(winner["Rk."])
            results.append({
                "Prize Type": "Cash",
                "Category": slot["category"],
                "Cat Rank": slot["category_rank"],
                "Prize Value": slot["amount"],
                "Rk.": winner["Rk."],
                "SNo": winner["SNo"],
                "Name": winner["Name"],
                "Rtg": winner["Rtg"],
                "Typ": winner["Typ"],
                "Gender": "F" if winner["is_female"] else "M",
            })
        else:
            results.append({
                "Prize Type": "Cash",
                "Category": slot["category"],
                "Cat Rank": slot["category_rank"],
                "Prize Value": slot["amount"],
                "Rk.": None,
                "SNo": None,
                "Name": "UNFILLED (No eligible player)",
                "Rtg": None,
                "Typ": None,
                "Gender": None,
            })

    cat_order = {c["name"]: idx for idx, c in enumerate(cash_categories)}
    results.sort(key=lambda r: (cat_order.get(r["Category"], 999), r["Cat Rank"]))
    return results


def allocate_items(
    df: pd.DataFrame,
    categories: list,
    prize_label: str,
    excluded_player_ranks: set | None = None,
) -> list:
    """Assigns at most ONE trophy or ONE medal per player."""
    if excluded_player_ranks is None:
        excluded_player_ranks = set()

    ordered_cats = sorted(categories, key=lambda c: c.get("priority", 99))
    assigned_ranks = set(excluded_player_ranks)
    results = []

    for cat in ordered_cats:
        count = int(cat["count"])
        for cat_rank in range(1, count + 1):
            winner = None
            for _, player in df.iterrows():
                if player["Rk."] in assigned_ranks:
                    continue
                if is_eligible(player, cat["filter"]):
                    winner = player
                    break

            if winner is not None:
                assigned_ranks.add(winner["Rk."])
                results.append({
                    "Prize Type": prize_label,
                    "Category": cat["name"],
                    "Cat Rank": cat_rank,
                    "Prize Value": prize_label,
                    "Rk.": winner["Rk."],
                    "SNo": winner["SNo"],
                    "Name": winner["Name"],
                    "Rtg": winner["Rtg"],
                    "Typ": winner["Typ"],
                    "Gender": "F" if winner["is_female"] else "M",
                })
            else:
                results.append({
                    "Prize Type": prize_label,
                    "Category": cat["name"],
                    "Cat Rank": cat_rank,
                    "Prize Value": prize_label,
                    "Rk.": None,
                    "SNo": None,
                    "Name": "UNFILLED (No eligible player)",
                    "Rtg": None,
                    "Typ": None,
                    "Gender": None,
                })

    cat_order = {c["name"]: idx for idx, c in enumerate(categories)}
    results.sort(key=lambda r: (cat_order.get(r["Category"], 999), r["Cat Rank"]))
    return results


def build_player_summary(df: pd.DataFrame, cash_res: list, trophy_res: list, medal_res: list) -> pd.DataFrame:
    """Combines Cash, Trophy, and Medal awards into a single row per winning player."""
    cash_map = {r["Rk."]: r for r in cash_res if r["Rk."] is not None}
    trophy_map = {r["Rk."]: r for r in trophy_res if r["Rk."] is not None}
    medal_map = {r["Rk."]: r for r in medal_res if r["Rk."] is not None}

    winning_ranks = sorted(set(cash_map.keys()) | set(trophy_map.keys()) | set(medal_map.keys()))
    rows = []

    for rk in winning_ranks:
        p = df[df["Rk."] == rk].iloc[0]
        c = cash_map.get(rk)
        t = trophy_map.get(rk)
        m = medal_map.get(rk)

        rows.append({
            "Final Rank": rk,
            "SNo": p["SNo"],
            "Player Name": p["Name"],
            "Rating": p["Rtg"] if p["Rtg"] > 0 else "Unrated",
            "Typ": p["Typ"],
            "Gender": "F" if p["is_female"] else "M",
            "Cash Prize (INR)": c["Prize Value"] if c else 0,
            "Cash Category": f"{c['Category']} (#{c['Cat Rank']})" if c else "-",
            "Trophy": f"{t['Category']} (#{t['Cat Rank']})" if t else "-",
            "Medal": f"{m['Category']} (#{m['Cat Rank']})" if m else "-",
        })

    return pd.DataFrame(rows)


def export_excel_report(summary_df: pd.DataFrame, cash_df: pd.DataFrame, trophy_df: pd.DataFrame, medal_df: pd.DataFrame) -> bytes:
    """Generates a multi-sheet Excel workbook in memory."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        summary_df.to_excel(writer, sheet_name="Player_Summary", index=False)
        cash_df.to_excel(writer, sheet_name="Cash_Prizes", index=False)
        trophy_df.to_excel(writer, sheet_name="Trophies", index=False)
        medal_df.to_excel(writer, sheet_name="Medals", index=False)
    return output.getvalue()


# ======================== STREAMLIT UI ========================
st.set_page_config(page_title="Chess Prize Distributor", layout="wide")
st.title("Chess Tournament Prize Distributor")

config = load_config()
config.setdefault("settings", {})

with st.sidebar:
    st.header("1. Load Final Standings")
    input_mode = st.radio(
        "Choose input source:",
        ["Chess-Results Link (URL)", "Upload Excel File (.xlsx)"],
    )

    tournament_url = ""
    uploaded_file = None

    if input_mode == "Chess-Results Link (URL)":
        tournament_url = st.text_input(
            "Paste Final Standings URL:",
            placeholder="https://s2.chess-results.com/tnr1493049.aspx?lan=1&art=1&rd=9...",
        )
        if st.button("Refresh Standings from Web"):
            fetch_chess_results_url.clear()
    else:
        uploaded_file = st.file_uploader("Upload Chess-Results Excel (.xlsx)", type=["xlsx"])

    st.header("2. Dynamic Prize Configuration")
    st.caption("Edit prize counts or values below. Click 'Save Prize Rules' to persist.")

    exclude_trophies = st.checkbox(
        "Exclude Trophy winners from Open Medals",
        value=config["settings"].get("exclude_trophy_winners_from_open_medals", True),
    )
    exclude_cash = st.checkbox(
        "Exclude Cash winners from Open Medals",
        value=config["settings"].get("exclude_cash_winners_from_open_medals", True),
    )
    config["settings"]["exclude_trophy_winners_from_open_medals"] = exclude_trophies
    config["settings"]["exclude_cash_winners_from_open_medals"] = exclude_cash

    with st.expander("Edit Cash Prizes", expanded=False):
        for cat in config["cash_categories"]:
            st.markdown(f"**{cat['name']}**")
            for idx, tier in enumerate(cat["tiers"]):
                col1, col2 = st.columns(2)
                tier["count"] = col1.number_input(
                    f"Slots (Tier {idx+1})",
                    min_value=0,
                    value=int(tier["count"]),
                    key=f"cash_cnt_{cat['name']}_{idx}",
                )
                tier["amount"] = col2.number_input(
                    f"Amount ₹ (Tier {idx+1})",
                    min_value=0,
                    step=100,
                    value=int(tier["amount"]),
                    key=f"cash_amt_{cat['name']}_{idx}",
                )

    with st.expander("Edit Trophies", expanded=False):
        for cat in config["trophy_categories"]:
            cat["count"] = st.number_input(
                f"{cat['name']} Count",
                min_value=0,
                value=int(cat["count"]),
                key=f"trophy_{cat['name']}",
            )

    with st.expander("Edit Medals", expanded=False):
        for cat in config["medal_categories"]:
            cat["count"] = st.number_input(
                f"{cat['name']} Count",
                min_value=0,
                value=int(cat["count"]),
                key=f"medal_{cat['name']}",
            )

    if st.button("Save Prize Rules"):
        save_config(config)
        st.success("Prize rules saved to prize_config.json!")

# Load player standings from selected source
df_players = None
try:
    if input_mode == "Chess-Results Link (URL)" and tournament_url.strip():
        with st.spinner("Fetching standings directly from Chess-Results..."):
            df_players = fetch_chess_results_url(tournament_url)
    elif input_mode == "Upload Excel File (.xlsx)" and uploaded_file is not None:
        df_players = parse_chess_results_excel(uploaded_file)
except Exception as e:
    st.error(f"Error loading standings: {e}")

if df_players is not None:
    with st.expander("Optional: Tag Differently Abled Players", expanded=False):
        player_options = [f"Rk {r['Rk.']} - {r['Name']} (SNo {r['SNo']})" for _, r in df_players.iterrows()]
        selected_da = st.multiselect("Select Differently Abled Players:", options=player_options)
        selected_ranks = {int(item.split(" - ")[0].replace("Rk ", "")) for item in selected_da}
        df_players["is_diff_abled"] = df_players["Rk."].isin(selected_ranks)

    # Run independent allocations for Cash, Trophies, and Medals
    cash_results = allocate_cash(df_players, config["cash_categories"])
    trophy_results = allocate_items(df_players, config["trophy_categories"], "Trophy")

    excluded_for_medals = set()
    if config["settings"].get("exclude_trophy_winners_from_open_medals", True):
        excluded_for_medals |= {r["Rk."] for r in trophy_results if r["Rk."] is not None}
    if config["settings"].get("exclude_cash_winners_from_open_medals", True):
        excluded_for_medals |= {r["Rk."] for r in cash_results if r["Rk."] is not None}

    medal_results = allocate_items(
        df_players, config["medal_categories"], "Medal", excluded_player_ranks=excluded_for_medals
    )

    df_cash = pd.DataFrame(cash_results)
    df_trophy = pd.DataFrame(trophy_results)
    df_medal = pd.DataFrame(medal_results)
    df_summary = build_player_summary(df_players, cash_results, trophy_results, medal_results)

    # Metrics row
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Players", len(df_players))
    m2.metric("Total Cash Awarded", f"₹{df_summary['Cash Prize (INR)'].sum():,}")
    m3.metric("Trophies Awarded", len(df_trophy[df_trophy["Rk."].notna()]))
    m4.metric("Medals Awarded", len(df_medal[df_medal["Rk."].notna()]))

    excel_bytes = export_excel_report(df_summary, df_cash, df_trophy, df_medal)
    st.download_button(
        label="Download Complete Prize Distribution (Excel)",
        data=excel_bytes,
        file_name="Final_Prize_Distribution.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    tab1, tab2, tab3, tab4 = st.tabs(["Player-Wise Summary", "Cash Prizes", "Trophies", "Medals"])
    with tab1:
        st.dataframe(df_summary, use_container_width=True)
    with tab2:
        st.dataframe(df_cash, use_container_width=True)
    with tab3:
        st.dataframe(df_trophy, use_container_width=True)
    with tab4:
        st.dataframe(df_medal, use_container_width=True)
else:
    st.info("Paste a Chess-Results standings URL (or upload an Excel file) in the left sidebar to calculate prize distributions.")