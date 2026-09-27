# Customs Clearance Engine - File Architecture Guide

## High Priority (Core Backend & Logic)

### 1. `customs/models.py`
**What it does:** Defines the entire database schema using Django's ORM. 
**Why it matters:** It handles the relational mapping of `User`, `Shipment`, `Declaration`, `HSCode`, `DutyAssessment`, and `Payment`. This is where we defined `shipment_ref` generation and our status enums.

### 2. `customs/serializers.py`
**What it does:** Translates complex database models into JSON data.
**Why it matters:** When the React frontend asks for data, the serializers format it correctly. It also handles basic validation (e.g., ensuring `ShipmentCreateSerializer` only accepts specific fields).

### 3. `customs/views.py` & `customs/dashboards.py`
**What it does:** Defines the REST API endpoints and business logic.
**Why it matters:** `views.py` controls the ModelViewSets for CRUD operations, and enforcing permissions (`IsCustomsOfficer`). `dashboards.py` houses the optimized raw SQL queries and Django aggregations used to generate the charts.

### 4. `customs/ml/hs_suggester.py` & `customs/tasks.py`
**What it does:** The Machine Learning and Asynchronous worker logic.
**Why it matters:** 
- `hs_suggester.py` uses TF-IDF and Cosine Similarity to compare incoming product descriptions against known tariff codes to suggest the best `HSCode`.
- `tasks.py` contains the Celery asynchronous jobs that execute the ML predictions (like Risk Scoring) in the background so the API doesn't freeze.

---

## Medium Priority (Database & Infrastructure)

### 5. `sql/triggers_and_constraints.sql`
**What it does:** Raw SQL script executed directly in PostgreSQL.
**Why it matters:** Contains the unbreakable database logic. It sets up the `customs_auditlog` and the append-only trigger function that logs all `INSERT/UPDATE/DELETE` operations.

### 6. `customs_project/settings.py`
**What it does:** The central configuration file for the Django backend.
**Why it matters:** Configures the database connection, Celery broker URL (Redis), installed apps, CORS policies, and JWT token authentication settings.

### 7. `docker-compose.yml`
**What it does:** Orchestrates the deployment of the entire system.
**Why it matters:** Maps the ports, links the containers together (so Django can find Postgres and Redis), and defines the volume mounts for persistent data and ML artifacts.

---

## High Priority (Frontend React SPA)

### 8. `frontend/src/App.jsx` & `frontend/src/contexts/AuthContext.jsx`
**What it does:** The entry point of the React application.
**Why it matters:** Handles React Router logic (protected routes vs login page). `AuthContext` manages the JWT tokens in `localStorage` and handles the login/logout state globally.

### 9. `frontend/src/api/client.js`
**What it does:** Axios API client configuration.
**Why it matters:** Automatically intercepts every request to attach the `Authorization: Bearer <token>` header, and automatically handles refreshing the token if it expires.

### 10. `frontend/src/components/layout/NewShipmentPanel.jsx`
**What it does:** The sliding panel for "Manual Shipment Adder".
**Why it matters:** Handles a multi-step form to create a Shipment first, and then attach a Declaration (items). Uses React Query mutations to post data to the API.

### 11. `frontend/src/pages/DashboardPage.jsx`
**What it does:** The main visual interface.
**Why it matters:** Uses Recharts to render the interactive graphs. It consumes the data endpoints (`useShipmentStats`, `useRiskStats`) to populate the KPIs and timeline.
