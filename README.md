<p align="center"><img src="docs/logo.svg" alt="ShopMind AI" width="420"></p>

# ShopMind AI - E-commerce Intelligence Platform

Explore 120k+ Amazon Beauty and Fashion products, forecast demand, see what customers really think with a
transformer, and ask questions in plain English: SQL, forecasts and review Q&A behind one chat box.
Runs on a laptop CPU, no local LLM.

## Screenshots
| | |
|---|---|
| ![Dashboard](assets/dashboard.png) | ![Product Explorer](assets/product-explorer.png) |
| ![Forecasting](assets/forecasting.png) | ![Sentiment Insights](assets/sentiment-insights.png) |
| ![AI Assistant](assets/ai-assistant.png) | |

## Quickstart (Windows PowerShell)
```powershell
py -3.12 -m venv venv; .\venv\Scripts\Activate.ps1          # 1. environment
pip install -r requirements.txt                              # 2. dependencies
Copy-Item .env.example .env                                  # 3. then add your GEMINI_API_KEY to .env
python run_pipeline.py                                       # 4. download, build tables, train, score, index (cached)
streamlit run app/Home.py                                    # 5. dashboard
```
If activation is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
Pipeline steps can be selected: `python run_pipeline.py --skip sentiment rag`. Stop Streamlit before rebuilding tables.
Optional: `python -m src.check_llm` tests the key and saves the chosen Flash model.
To use Claude instead of Gemini set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` in `.env`.

## Architecture
```mermaid
flowchart LR
    A[Amazon Reviews 2023<br/>jsonl] -->|ingest.py| B[(Raw files)]
    B -->|DuckDB transform.py| C[(Parquet tables<br/>products, reviews, weekly)]
    C --> D[features.py] --> E[forecast.py<br/>Ridge / RF / HistGB]
    C --> F[sentiment.py<br/>DistilBERT CPU] --> G[(sentiment cache)]
    C --> H[rag.py<br/>MiniLM + FAISS] --> I[(index cache)]
    C --> J[agent.py<br/>LangGraph]
    E --> J
    H --> J
    J -->|llm.py| K{{Gemini / Claude}}
    F -->|on-demand summary| K
    C & E & G & I & J --> L[Streamlit dashboard]
```
**Agent:** router node (LLM picks tools) -> tools (`sql_tool`, `forecast_tool`, `review_rag_tool`, `product_lookup_tool`)
-> answer node. Memory via LangGraph `MemorySaver`. SQL is validated (single read-only SELECT, no file functions,
`LIMIT 200`), runs on a read-only DuckDB connection and is retried once with the error message.
Everything expensive is cached on disk; the LLM is only called on demand.

## Results (this run)
| Item | Result |
|---|---|
| Catalog | 122,780 products, 1,952,336 reviews (All_Beauty + Amazon_Fashion, products with an image and 5+ reviews) |
| Forecast, categories | RandomForest: MAE 38.9 vs naive 40.5 = **4.0% lower MAE**, MAPE 13.6% |
| Forecast, products (top 200) | HistGradientBoosting: MAE 0.562 vs naive 0.608 = **7.4% lower MAE**, MAPE 54% vs 76% |
| Sentiment | DistilBERT-SST2 on 30,006 stratified reviews: **90.2% agreement** with stars on clear-cut reviews (4-5 vs 1-2 stars) |
| Confusion (positive %) | 1 star 5%, 2 stars 14%, 3 stars 35%, 4 stars 75%, 5 stars 94% |
| RAG | all-MiniLM-L6-v2 + FAISS over the most helpful reviews of the 2,000 most-reviewed products |
| Tests | `python -m pytest -q`: 43 pass offline (transforms, SQL guard, forecast, RAG, agent plumbing); 10 live-LLM questions run with `RUN_LIVE_LLM=1` |

Forecast metrics are **one-step-ahead on the last 26 weeks** (time-based split, no shuffling); 8-week forecasts are
recursive, with 80% intervals from held-out residuals widened by sqrt(horizon).

## Important notes and limitations
- **No sales data.** Weekly review count is only a *proxy* for demand. Reviews lag purchases and review volume in this
  dataset falls sharply after 2020, so forecasts describe review activity, not revenue.
- Gains over the naive baseline are modest (4% on categories, 7% on products): weekly review counts are noisy.
- The dataset ends part-way through its final weeks; incomplete trailing weeks are detected and dropped before training.
- Sentiment was scored on a 30k sample (about 1.5% of reviews). Only ~1,500 products have 3+ scored reviews;
  the rest show a star-based proxy (flagged `source = stars`). Aspect scores are keyword matches, not an LLM.
- Models are small CPU models; sarcasm and mixed reviews are misread, and SST-2 has no neutral class.
- Price is missing for many products and shown as a dash.
- The UCSD download URL was unreachable/404 when this was built, so `ingest.py` falls back to the Hugging Face
  mirror of the same raw files.
- LLM answers (summaries, RAG, text-to-SQL) can be wrong; sources and the SQL are shown for checking.
- Free-tier Gemini models are sometimes overloaded. `llm.py` then switches to another Flash or Flash-Lite model,
  so an answer can occasionally take a minute or two.

## Dataset citation
Hou, Y., Li, J., He, Z., Yan, A., Chen, X., McAuley, J. (2024). *Bridging Language and Items for Retrieval and
Recommendation.* arXiv:2403.03952. Amazon Reviews 2023, McAuley Lab, UCSD.

## Layout
`src/` pipeline and LLM code, `app/` Streamlit (pages, components, `assets/style.css`), `tests/`, `notebooks/eda.ipynb`,
`run_pipeline.py`.
