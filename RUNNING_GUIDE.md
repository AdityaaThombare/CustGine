# Customs Clearance Engine — Execution & Operations Manual

This comprehensive guide covers how to set up, initialize, run, seed, and demonstrate the **Unified Single-Window Customs & Trade Logistics Clearing Engine** in both **Docker (Full Microservices Stack)** and **Local Bare-Metal (Fast Development)** modes.

---

## System Architecture & Ports Overview

| Component | Technology | Default Port | Internal URL / Role |
|---|---|---|---|
| **Frontend UI** | React 18, Vite, Catppuccin | `80` (Docker) / `5173` (Dev) | Single Page Application (SPA) with JWT auth & Recharts |
| **Backend API** | Django 5, DRF, Gunicorn | `8000` | REST API, Admin Portal, DB triggers interface |
| **Relational DB** | PostgreSQL 16 | `5432` | BCNF schema, PL/pgSQL triggers, audit log tables |
| **Message Broker** | Redis 7 Alpine | `6379` | Celery task queue & cache backend |
| **Async ML Worker**| Celery 5 | — | Background risk scoring, ETA regressor, audit feeder |

---

## Method 1: Running with Docker Compose (Recommended)

This mode runs the complete microservices architecture (Database, Cache, API, Celery Worker, and Nginx Frontend) identically to a production deployment.

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running.
- Git or PowerShell terminal.

---

### Step 1: Environment File Configuration
Ensure a `.env` file exists in the project root. If you don't have one, copy `.env.example`:

**PowerShell (Windows):**
```powershell
Copy-Item .env.example .env
```

**Bash (Linux/macOS):**
```bash
cp .env.example .env
```

Key environment settings in `.env`:
```env
DEBUG=False
SECRET_KEY='your-secure-secret-key-for-django'
ALLOWED_HOSTS=localhost,127.0.0.1,web,nginx

POSTGRES_DB=customs_engine
POSTGRES_USER=customs_user
POSTGRES_PASSWORD=your_secure_password
POSTGRES_HOST=db
POSTGRES_PORT=5432

REDIS_URL=redis://redis:6379/0
RISK_SCORE_INSPECTION_THRESHOLD=0.65
```

---

### Step 2: Build & Start All Containers
Launch the container cluster in the background:

```powershell
docker compose up --build -d
```

Check status to ensure all 5 services are healthy:
```powershell
docker compose ps
```

You should see:
- `customs_clearance_engine-db-1` (healthy)
- `customs_clearance_engine-redis-1` (running)
- `customs_clearance_engine-web-1` (running)
- `customs_clearance_engine-celery_worker-1` (running)
- `customs_clearance_engine-nginx-1` (running)

---

### Step 3: Run Database Migrations
Run Django migrations to construct the tables in PostgreSQL:

```powershell
docker compose exec web python manage.py migrate
```

---

### Step 4: Apply PostgreSQL PL/pgSQL Triggers & Views
The database contains custom triggers (`prevent_illegal_shipment_transition`, `audit_trail_trigger`) and reporting SQL views. Load them directly into PostgreSQL:

**In Windows PowerShell:**
```powershell
Get-Content sql/triggers_and_constraints.sql | docker compose exec -T db psql -U customs_user -d customs_engine
```

**In Linux/macOS Bash:**
```bash
docker compose exec -T db psql -U customs_user -d customs_engine < sql/triggers_and_constraints.sql
```

---

### Step 5: Seed Tariff Data & Realistic Prototype Datasets

1. **Seed Official HS Tariff Codes:**
```powershell
docker compose exec web python manage.py seed_hscodes
```

2. **Seed Rich Operational Shipments, ML Inferences & Payments:**
```powershell
# Generates 40 shipments with realistic distributions, inspection records, and payments
docker compose exec web python manage.py seed_sample_data --count 40
```
*(Tip: Add `--clear` if you want to wipe and re-seed the operational data cleanly).*

---

### Step 6: Create Administrator Superuser
To access the Django Admin panel and test full admin privileges:

```powershell
docker compose exec web python manage.py createsuperuser
```
Follow the interactive prompts to set username (e.g. `admin`), email, and password.

---

### Step 7: Access the System
Once started:
- **Frontend Dashboard (Web App):** [http://localhost](http://localhost) (Port 80)
- **Django REST API Root:** [http://localhost:8000/api/](http://localhost:8000/api/)
- **Django Admin Portal:** [http://localhost:8000/admin/](http://localhost:8000/admin/)

---

### Stopping the Services
To safely spin down all containers while preserving database volume data:
```powershell
docker compose down
```

To stop containers AND wipe all database volumes (fresh reset):
```powershell
docker compose down -v
```

---

## Method 2: Running in Local Bare-Metal Mode (Without Docker)

Use this mode if you want to run the project locally without spinning up Docker Desktop containers.

### Prerequisites
- Python 3.10+ installed
- Node.js 18+ & npm installed
- Local PostgreSQL instance (or Docker running only PostgreSQL: `docker compose up -d db redis`)

---

### Step 1: Backend Setup (Python / Django)

1. **Create and activate virtual environment:**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. **Install Python dependencies:**
```powershell
pip install -r requirements.txt
```

3. **Configure local database settings in `.env`:**
Set `DB_HOST=localhost` and your local PostgreSQL password.

4. **Run migrations and seeds:**
```powershell
python manage.py migrate
python manage.py seed_hscodes
python manage.py seed_sample_data --count 40
python manage.py createsuperuser
```

5. **Start Django development server:**
```powershell
python manage.py runserver 127.0.0.1:8000
```

> **Note on Celery & ML Scoring:** The backend contains a built-in synchronous fallback. If Redis/Celery is not running, ML risk scoring automatically executes synchronously in the request lifecycle without erroring out.

---

### Step 2: Frontend Setup (React / Vite)

In a second terminal window:

1. **Navigate to the frontend directory:**
```powershell
cd frontend
```

2. **Install frontend packages:**
```powershell
npm install
```

3. **Start the Vite development server:**
```powershell
npm run dev
```

4. **Access the Application:**
Open your browser to: **`http://localhost:5173`**
(API requests to `/api/*` are automatically reverse-proxied to `http://localhost:8000`).

---

## Offline ML Training Pipeline (Optional / Model Retraining)

Pre-trained models are already provided in the repository under `customs/ml/artifacts/`. If you want to demonstrate training the models from scratch on synthetic datasets:

1. Navigate to the `ml_training` directory:
```powershell
cd ml_training
```

2. Generate realistic synthetic trade datasets:
```powershell
python generate_synthetic_data.py
```

3. Train each model:
```powershell
# 1. Train Isolation Forest & XGBoost Risk Scorer
python train_risk_model.py

# 2. Train Random Forest Clearance-Time ETA Regressor
python train_clearance_model.py

# 3. Train TF-IDF + Naive Bayes HS-Code Suggester
python train_hs_classifier.py
```

4. Copy the resulting `.joblib` / `.pkl` model artifacts into `customs/ml/artifacts/`.

---

## Demo Walkthrough & Testing Workflows

### 1. Pre-configured Demonstration Accounts

When `seed_sample_data` is executed, the following accounts and profiles exist in the system:

| Username | Role | Primary Permissions & Features |
|---|---|---|
| `admin` (or your superuser) | Admin | Full control over all shipments, tariffs, views, logs, and user management. |
| `sample_importer` | Importer/Exporter | Can file new shipments, submit declarations, view own shipments, and make simulated duty payments. |
| `sample_officer` | Customs Officer | Can perform formal duty assessments, review valuations, and approve tariff classifications. |
| `sample_inspector` | Customs Inspector | Can log physical inspection results (PASS / FAIL) and record inspection notes. |

*(To log in with seeded accounts, use the superuser account or set a password via Django Admin).*

---

### 2. Testing the "Manual Shipment Adder" (Left-Pane Wizard)
1. Log in to the web app (`http://localhost` or `http://localhost:5173`).
2. Click **"File New Shipment"** in the left sidebar.
3. **Step 1 (Shipment Details):**
   - Direction: `IMPORT`
   - Carrier: `Maersk Line`
   - Port of Entry: `JNPT Nhava Sheva`
   - Origin Country: `Germany`
   - Click **Continue**.
4. **Step 2 (Commodity & AI Suggestion):**
   - Type a description: `High performance 15-inch portable laptop computers with Intel processors`
   - Click the **"AI Suggest"** button. The ML model predicts the HS Tariff Code (e.g. `84713010`) with a confidence percentage.
   - Click the suggestion to populate the code automatically.
   - Enter Declared Value: `500000`
   - Enter Quantity: `10`
   - Click **Continue**.
5. **Step 3 (Review & Submit):**
   - Review the filing breakdown and click **Submit Filing**.
   - The shipment is created (`FILED` status), the declaration is linked, and Celery / async inference triggers the ML Risk Scorer.

---

### 3. Testing Manual ML Rescoring
1. Click **"Shipments"** in the navigation bar.
2. Select any shipment to open its **Shipment Detail** view.
3. Locate the **"ML Risk & ETA Assessment"** card.
4. Click **"Re-run ML Engine"**.
5. The button displays a spinning indicator while the XGBoost model recalculates the risk score, fraud flags, and ETA in real time.

---

### 4. Testing Duty Assessment & e-Payment Clearance
1. Open a shipment with status `DUTY_PENDING`.
2. Inspect the **Assessed Duty** column and the calculated Basic Customs Duty (BCD) + IGST + Cess.
3. Click the **"Pay Duty via ICEGATE"** button.
4. The simulated gateway processes the transaction, records the gateway transaction reference, updates payment to `COMPLETED`, and transitions the shipment status to `CLEARED` (with DB trigger verification).

---

### 5. Viewing Real-time Analytics & DB Audit Logs
- **Dashboard:** Interactive Catppuccin charts displaying 30-day shipment timelines, status donut charts, and risk tier distributions.
- **ML Prediction Logs:** Tabulated logs showing input features, model versions (`v2.1-xgb`, `v1.4-rf`), and raw outputs for every inference.
- **Audit Logs:** Direct inspection of append-only database audit records (`audit_log` table) populated automatically by PostgreSQL triggers on every `INSERT` and `UPDATE`.

---

## Troubleshooting & FAQ

### Q1: Port 80 or Port 5432 is already in use
If another service on your machine uses port 80 (e.g. IIS, Skype) or 5432 (local PostgreSQL):
- Open `docker-compose.yml` and change the host port mapping:
  - For Nginx: change `"80:80"` to `"8080:80"`. Access the frontend at `http://localhost:8080`.
  - For PostgreSQL: change `"5432:5432"` to `"5433:5432"`.

### Q2: "This field is required" error when filing shipment
Ensure you are using the latest updated files. The `ShipmentCreateSerializer` includes `id` and `shipment_ref` as read-only fields so the frontend immediately receives the generated ID to link the declaration.

### Q3: Celery task warning "Celery not available"
If Redis or the Celery worker is offline during local development, the backend automatically triggers the ML scoring synchronously. Your shipments will still be scored without error.
