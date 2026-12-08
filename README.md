# Chess Tournament Prize Distributor

An automated prize allocation web application built with **Python** and **Streamlit** for FIDE-rated and open chess tournaments. It ingests final standings directly from a **Chess-Results URL** or an exported `.xlsx` file, applies multi-pool constraint rules so every player receives the highest possible prize without duplicate awards, and exports a formatted multi-sheet Excel report.

---

## Key Features

* **Direct URL Ingestion & Excel Fallback:** Paste any `chess-results.com` final standings link (automatically enforcing `zeilen=99999` to capture all players on a single page) or upload a local Chess-Results Excel export.
* **Three Independent Prize Pools:** Evaluates **Cash**, **Trophies**, and **Medals** independently—allowing a player to win one cash prize, one trophy, and one medal without winning duplicates within the same pool.
* **Value-First Global Cash Allocation:** Flattens all cash prize slots across Open, Rating, and Special categories, sorts them descending by prize value, and assigns each slot to the highest-ranked eligible player—guaranteeing maximum payout per player and automatic rank roll-downs.
* **Chess-Results Normalization:** Automatically detects header rows, handles unrated players (`0` or blank ratings), and reconciles inconsistent gender/age tags (`sex == 'w'` vs. `F07`–`F15` tags).
* **Dynamic No-Code Configuration:** Edit prize tier counts, cash values, trophy counts, and medal exclusion rules directly in the browser UI and persist them to `prize_config.json`.
* **4-Tab Excel Export:** Generates a downloadable `Final_Prize_Distribution.xlsx` workbook containing `Player_Summary`, `Cash_Prizes`, `Trophies`, and `Medals`.

---

## Project Structure

```text
Chess-Prize-Distributor/
├── app.py               # Streamlit UI, HTML/Excel parser, and allocation engine
├── prize_config.json    # Dynamic prize structure, eligibility filters, and tier values
├── requirements.txt     # Python dependencies
├── .gitignore           # Excludes virtual environments and local tournament data
└── README.md            # Project documentation