> **SUPERSEDED (historical snapshot).** Written before the multi-role portal work; some statements (e.g. the HS suggester using cosine similarity, ML auto-routing, the SPA as the only UI) no longer describe the system. See README.md and docs/ for the current state.

# Customs Clearance Engine - Progress & Tech Stack Report

## 1. Project Overview & Progress
The Customs Clearance Engine (Unified SWIFT / RMS Portal) was developed as an advanced Database Management System (DBMS) project. The goal was to build a secure, full-stack web application that simulates a national customs portal, complete with Role-Based Access Control (RBAC), an automated Risk Management System (RMS) using Machine Learning, and strict database-level security.

### What Has Been Achieved So Far:
1. **Database Schema & Constraints**:
   - Designed a robust relational schema in PostgreSQL to handle Users, Shipments, Declarations, HS Codes (Tariff scheduling), Inspections, Payments, and Audit Logs.
   - Enforced database-level integrity using advanced SQL constraints, Foreign Keys, and database triggers.
2. **Security & Auditability**:
   - Implemented an immutable, append-only `customs_auditlog` table utilizing **PostgreSQL Triggers**. Any `INSERT`, `UPDATE`, or `DELETE` on critical tables is automatically logged at the database layer (impervious to application-level bypasses).
   - Enforced PostgreSQL `REVOKE/GRANT` privileges so that the application user can only `INSERT` into the audit log but never `UPDATE` or `DELETE` from it.
3. **Backend API Development**:
   - Built a RESTful API using Django REST Framework (DRF) to serve the frontend.
   - Handled JWT (JSON Web Token) based authentication.
   - Implemented dynamic query optimization (`select_related`, `prefetch_related`) to prevent N+1 query bottlenecks.
4. **Machine Learning Integration (RMS)**:
   - Built an automated Risk Management System (RMS) that uses an Isolation Forest model to flag anomalous shipments (fraud detection).
   - Built an HS Code Suggester using TF-IDF and Cosine Similarity to automatically classify product descriptions into standardized tariff codes.
   - Deployed these ML tasks asynchronously using Celery and Redis to prevent blocking the main web threads.
5. **Interactive Frontend Dashboard**:
   - Built a modern Single Page Application (SPA) using React and Vite.
   - Integrated dynamic charting (Recharts) to visualize customs data (clearance times, duty revenue, risk distribution).
   - Designed a beautiful, accessible UI utilizing the Catppuccin color palette and Lucide icons.
6. **Containerization & DevOps**:
   - Dockerized the entire stack into microservices (Frontend Nginx, Backend Django, Celery Worker, PostgreSQL, Redis) using `docker-compose`.

---

## 2. Technology Stack & Versions

| Component | Technology / Framework | Version | Purpose |
| :--- | :--- | :--- | :--- |
| **Relational Database** | PostgreSQL | `16.3` | Primary data store, SQL triggers, strict relational integrity. |
| **Backend Framework** | Python / Django | `5.0.6` | ORM, business logic, security middleware, and core API. |
| **API Layer** | Django REST Framework | `3.15.1` | Serialization of database models to JSON and REST endpoints. |
| **Message Broker** | Redis | `7.2.5` | In-memory datastore for caching and queuing background tasks. |
| **Async Task Queue** | Celery | `5.4.0` | Executes ML predictions (Risk scoring & HS Code suggestions) in the background. |
| **Machine Learning** | Scikit-Learn | `1.5.0` | TF-IDF Vectorization, Isolation Forest for anomaly/fraud detection. |
| **Data Processing** | Pandas / NumPy | `2.2.2` / `1.26.4` | Data manipulation during ML artifact training. |
| **Frontend Framework** | React / ReactDOM | `18.3.1` | Component-based user interface rendering. |
| **Build Tool** | Vite | `5.4.6` | Lightning-fast frontend compilation and hot-module replacement. |
| **Data Fetching** | TanStack React Query | `5.56.2` | Client-side state management, caching, and API syncing. |
| **Charting Library** | Recharts | `2.12.7` | Rendering the SVGs for the dashboard analytics. |
| **Web Server / Proxy** | Nginx | `alpine` | Serves the built React static files and reverse proxies API requests to Django. |
| **Containerization** | Docker / Compose | `Latest` | Orchestrates and isolates all the services to ensure environment parity. |
