# AI Legal Assistant

An intelligent Legal RAG (Retrieval-Augmented Generation) web application that enables authenticated users to upload legal PDFs, ask questions in natural language, receive strictly document-grounded answers with source citations, and persist their conversation history.

## Features

* **Google OAuth / OIDC Authentication:** Secure login via Streamlit OIDC (`st.login("google")`) with role selection (`Student / General User` or `Lawyer`).
* **JWT Session Management & Revocation:** Signs per-session application JWTs (`HS256`) tracked in MongoDB (`user_sessions`) with TTL expiration and explicit logout revocation.
* **Welcome Emails:** Sends a welcome email via Resend on first-time user registration without blocking sign-in if email delivery is unconfigured or fails.
* **PDF Document Processing:** Upload multiple legal PDFs, parse text via `PDFPlumberLoader` using temporary files cleaned up immediately after loading, and split into overlapping chunks.
* **Hybrid Retrieval & RRF:** Combines dense semantic search (`Chroma` with `sentence-transformers/all-MiniLM-L6-v2`) and sparse keyword search (`BM25Retriever`) aggregated via Reciprocal Rank Fusion (RRF).
* **Cross-Encoder Reranking:** Reranks fused candidates using `BAAI/bge-reranker-base` before passing top chunks to the LLM.
* **Grounded Legal Answers with Citations:** Generates concise answers using Groq (`openai/gpt-oss-120b`) strictly from retrieved document context, displayed alongside expandable source and page citations.
* **Persistent User Chat History:** Stores and retrieves user-isolated conversations and citations in MongoDB Atlas, with a sidebar control to clear chat history.
* **Dev Container Support:** Pre-configured `.devcontainer/devcontainer.json` for running the Streamlit app in VS Code Dev Containers or GitHub Codespaces.

## Tech Stack

* **Frontend & Auth UI:** Streamlit (`>=1.42.0`), Authlib
* **RAG & LLM Orchestration:** LangChain, LangChain Groq (`openai/gpt-oss-120b`)
* **Retrieval & Reranking:** ChromaDB, `rank-bm25`, HuggingFace Embeddings (`sentence-transformers/all-MiniLM-L6-v2`), Sentence Transformers Cross-Encoder (`BAAI/bge-reranker-base`)
* **PDF Parsing:** `pdfplumber`
* **Database & Sessions:** MongoDB Atlas (`pymongo`), `PyJWT`
* **Transactional Email:** Resend

## System Architecture

```text
Authentication & Persistence:
Google OIDC → User Profile & Role Sync (MongoDB) → Welcome Email (Resend, first signup)
            → Application JWT + Session Record (MongoDB) → Per-User Chat History & Citations

Document Indexing:
Legal PDFs → PDFPlumberLoader → RecursiveCharacterTextSplitter → Chroma Vector Store + BM25 Retriever

Question Answering:
User Query → Vector Retrieval + BM25 Retrieval → Reciprocal Rank Fusion (RRF)
           → Cross-Encoder Reranking → Groq LLM → Grounded Answer + Expandable Citations
```

## Project Structure

```text
├── .devcontainer/
│   └── devcontainer.json       # Python 3.11 Dev Container & Streamlit startup config
├── .streamlit/
│   ├── config.toml             # Streamlit headless server and browser settings
│   └── secrets.toml            # Local OAuth, MongoDB, JWT, and Resend secrets (gitignored)
├── auth/
│   ├── __init__.py
│   ├── authentication.py       # Google OIDC coordinator, profile role check, sidebar account/logout
│   ├── email_service.py        # Welcome email delivery via Resend for new users
│   ├── jwt_handler.py          # App JWT generation, verification, and MongoDB session revocation
│   └── user_service.py         # User lookup, registration, login tracking, and role management
├── database/
│   ├── __init__.py
│   ├── chat_service.py         # Save, fetch, and clear per-user chat history & citations
│   └── mongodb.py              # MongoDB Atlas client, collection helpers, and index setup
├── app.py                      # Main Streamlit application entry point
├── config.py                   # Model, chunking, retrieval, reranker, and GROQ_API_KEY config
├── rag_pipeline.py             # Hybrid retrieval, RRF, cross-encoder reranking, and Groq QA chain
├── vector_database.py          # PDF loading, chunking, Chroma indexing, and BM25 initialization
├── requirements.txt            # Python dependencies
├── __init__.py
├── .gitignore
└── .env                        # Environment variables (gitignored)
```

## Setup & Configuration

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure `.env`

Create a `.env` file in the project root:

```env
GROQ_API_KEY=your_groq_api_key

# Optional env fallbacks (if not configured in .streamlit/secrets.toml)
# MONGODB_URI=your_mongodb_atlas_connection_string
# JWT_SECRET_KEY=your_random_jwt_secret
# RESEND_API_KEY=your_resend_api_key
# RESEND_FROM_EMAIL=AI Legal Assistant <welcome@yourdomain.com>
```

### 3. Configure `.streamlit/secrets.toml`

Create `.streamlit/secrets.toml` with your Google OIDC, MongoDB Atlas, JWT, and Resend settings:

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "your_random_cookie_secret"

[auth.google]
client_id = "your_google_client_id.apps.googleusercontent.com"
client_secret = "your_google_client_secret"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

[database]
mongodb_uri = "your_mongodb_atlas_connection_string"
database_name = "ai_legal_assistant"

[jwt]
secret_key = "your_random_jwt_secret"
algorithm = "HS256"
access_token_expire_minutes = 30

[resend]
api_key = "your_resend_api_key"
from_email = "AI Legal Assistant <welcome@yourdomain.com>"
```

## Run Application

```bash
streamlit run app.py
```

Or open the repository in a compatible Dev Container / GitHub Codespaces environment, which installs `requirements.txt` and launches Streamlit on port `8501`.

## Disclaimer

This project is intended for legal information retrieval and document-based question answering. Responses should not be considered professional legal advice.
