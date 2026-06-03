# EuroTech Hackathon

Basic full-stack hackathon project.

## Tech Stack

- Frontend: Next.js, TypeScript, Tailwind
- Backend: FastAPI
- Data: pandas scripts
- LLM: Claude for explanations only, not core medical decisions
- Deployment target: Vercel for frontend, Render/Railway for backend

## Project Structure

```text
EuroTech-Hackathon/
├── backend/       # FastAPI backend
├── frontend/      # Next.js frontend
├── data/          # raw/processed data and data scripts
├── docs/          # project documentation
├── scripts/       # helper scripts
├── shared/        # shared schemas/types later
├── .env.example
├── .gitignore
└── README.md
```

## Requirements

Install these before running the project:

- Python 3.12
- Node.js LTS
- npm

Check versions:

```bash
python3.12 --version
node -v
npm -v
```

## Clone the Repo

```bash
git clone <repo-url>
cd EuroTech-Hackathon
```

Replace `<repo-url>` with the actual GitHub repository URL.

## Backend Setup

Go into the backend folder:

```bash
cd backend
```

Create a Python virtual environment:

```bash
python3.12 -m venv .venv
```

Activate the virtual environment:

```bash
source .venv/bin/activate
```

Install backend dependencies:

```bash
pip install -r requirements.txt
```

Run the FastAPI backend:

```bash
uvicorn app.main:app --reload
```

The backend should now run at:

```text
http://127.0.0.1:8000
```

Useful backend URLs:

```text
http://127.0.0.1:8000/health
http://127.0.0.1:8000/risk
http://127.0.0.1:8000/docs
```

The `/docs` route opens the automatic FastAPI API documentation.

## Frontend Setup

Open a second terminal.

From the project root:

```bash
cd frontend
```

Install frontend dependencies:

```bash
npm install
```

Create the local frontend environment file:

```bash
cp .env.example .env.local
```

Run the frontend:

```bash
npm run dev
```

The frontend should now run at:

```text
http://localhost:3000
```

## Environment Variables

The frontend needs to know where the backend is running.

Create this file:

```text
frontend/.env.local
```

It should contain:

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

There is also a root `.env.example` file for documenting project-level environment variables.

Example:

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
ANTHROPIC_API_KEY=your_key_here
DATA_DIR=data/processed
```

Do not commit real API keys.

## Running the Project Locally

You need two terminals.

Terminal 1: backend

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload
```

Terminal 2: frontend

```bash
cd frontend
npm run dev
```

Then open:

```text
http://localhost:3000
```

## Backend Dependencies

Backend dependencies are stored in:

```text
backend/requirements.txt
```

Current backend dependencies:

```txt
fastapi
uvicorn[standard]
pandas
python-dotenv
anthropic
```

After changing `requirements.txt`, reinstall with:

```bash
cd backend
source .venv/bin/activate
pip install -r requirements.txt
```

## Frontend Dependencies

Frontend dependencies are stored in:

```text
frontend/package.json
```

Install them with:

```bash
cd frontend
npm install
```

## Data Folder

The `data/` folder is for data processing.

Recommended structure:

```text
data/
├── raw/          # original/raw data files
├── processed/    # cleaned/generated files
└── scripts/      # pandas scripts
```

Raw and processed data files are ignored by Git by default, except `.gitkeep` files.

## Git Ignore Rules

These should not be committed:

```text
backend/.venv/
frontend/node_modules/
frontend/.next/
frontend/.env.local
.env
```

If unsure, check before committing:

```bash
git status
```

## Common Commands

Start backend:

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload
```

Start frontend:

```bash
cd frontend
npm run dev
```

Install backend dependencies:

```bash
cd backend
source .venv/bin/activate
pip install -r requirements.txt
```

Install frontend dependencies:

```bash
cd frontend
npm install
```

Check backend health:

```text
http://127.0.0.1:8000/health
```

Open frontend:

```text
http://localhost:3000
```

## Current Status

The project currently has:

- A working FastAPI backend
- A working Next.js frontend
- A frontend-backend connection through `NEXT_PUBLIC_API_URL`
- A placeholder `/risk` endpoint returning demo risk data

Next planned additions:

- Real data processing with pandas
- Case list endpoint
- Map view
- Risk badges
- Timeline
- Claude-generated explanations based only on deterministic backend results
