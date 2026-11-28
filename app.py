import streamlit as st

st.set_page_config(
    page_title="AI Legal Assistant",
)

from auth.authentication import require_authentication

current_user = require_authentication()

st.title("AI Legal Assistant")

from vector_database import index_documents
from rag_pipeline import answer_query
from database.chat_service import (
    clear_user_chat_history,
    get_user_chat_history,
    save_chat_message,
)

if "vector_db" not in st.session_state:
    st.session_state.vector_db = None

# Counter used to reset the text area by changing its key
if "query_counter" not in st.session_state:
    st.session_state["query_counter"] = 0

# Sidebar option to clear chat history
with st.sidebar:
    if st.button("Clear Chat History", use_container_width=True):
        clear_user_chat_history(current_user["id"])
        st.success("Chat history cleared.")
        st.rerun()

uploaded_files = st.file_uploader(
    "Upload Legal PDFs",
    type="pdf",
    accept_multiple_files=True
)

if uploaded_files:
    if st.button("Process PDFs"):
        with st.spinner("Processing PDFs..."):
            st.session_state.vector_db = index_documents(uploaded_files)

        st.success("PDFs processed successfully!")

# Display persistent user chat history inside a dedicated scrollable conversation box
chat_history = get_user_chat_history(current_user["id"])

st.subheader("Conversation")
conversation_box = st.container(height=500, border=True)

with conversation_box:
    if not chat_history:
        st.info("No conversation yet. Upload your legal PDFs above and ask a question below!")
    else:
        for chat in chat_history:
            with st.chat_message("user"):
                st.write(chat["question"])
            with st.chat_message("assistant"):
                st.write(chat["answer"])
                citations = chat.get("citations", [])
                if citations:
                    st.subheader("Retrieved Legal Sources")
                    for idx, cit in enumerate(citations):
                        source = cit.get("source", "Unknown Source")
                        page = cit.get("page", "N/A")
                        with st.expander(f"Source {idx+1} | {source} | Page {page}"):
                            st.write(cit.get("content", ""))

# Query input section placed outside of the conversation box
st.markdown("### Ask a Question")

# Changing the key forces Streamlit to render a fresh empty widget
user_query = st.text_area(
    "Ask a Legal Question",
    height=100,
    placeholder="Ask anything about uploaded documents...",
    label_visibility="collapsed",
    key=f"user_query_{st.session_state['query_counter']}",
)

if st.button("Ask AI Lawyer", type="primary"):
    if st.session_state.vector_db is None:
        st.error("Please upload and process PDFs first.")
    elif not user_query.strip():
        st.warning("Please enter a question.")
    else:
        with st.spinner("Thinking..."):
            response = answer_query(user_query, st.session_state.vector_db)

        # Save question, answer, and citations to MongoDB
        save_chat_message(
            user_id=current_user["id"],
            question=user_query,
            answer=response["answer"],
            documents=response.get("documents", []),
        )

        # Increment counter → new key → fresh empty text area on next run
        st.session_state["query_counter"] += 1
        st.rerun()
