from flask import Flask, request, jsonify
from flask_cors import CORS
from langchain_ollama import OllamaEmbeddings, OllamaLLM
from langchain_chroma import Chroma

app = Flask(__name__)
CORS(app)

# Initialize models
embeddings = OllamaEmbeddings(
    model="nomic-embed-text",
    base_url="http://localhost:11434"
)
vectorstore = Chroma(
    persist_directory="./college_db", 
    embedding_function=embeddings
)
llm = OllamaLLM(model="llama3.2:3b")

chat_history = []

@app.route('/api/chat', methods=['POST'])
def chat():
    global chat_history
    data = request.json
    user_query = data.get('query', '').strip()

    if not user_query:
        return jsonify({"error": "Query cannot be empty"}), 400

    # 1. Clean up typos, extract partial names, and handle context history
    recent_context = ""
    if chat_history:
        recent_context = "\n".join([f"{m['role']}: {m['content']}" for m in chat_history[-2:]])

    query_expansion_prompt = f"""You are an assistant preparing a search query for a college database.
Given the recent conversation history and the user's raw input, clean up any spelling typos (e.g. 'shyam bhdur' -> 'Shyam Bahadur'), expand partial names, and convert it into a clear search query.

Recent History:
{recent_context}

Raw User Input: {user_query}

Standalone Search Query:"""

    search_query = llm.invoke(query_expansion_prompt).strip()

    # 2. Retrieve top 12 relevant context chunks (higher k fixes incomplete lists)
    docs = vectorstore.similarity_search(search_query, k=12)
    context = "\n\n".join([doc.page_content for doc in docs])

    # 3. Generate response with explicit instructions for fuzzy matching
    system_prompt = f"""You are United Bot, the official AI assistant for United Group of Institutions (UCER / UGI).
Answer the user's question accurately using ONLY the college context below.

Rules:
1. Fuzzy Match Names: Treat partial names or spelling variations (e.g., 'Shyam Bahadur' vs 'Shyam Bahadur Verma') as referring to the same person.
2. If asking about GATE results, search for GATE ranks, qualified students, or GATEWAY TO GATE programs in the text.
3. If the information is truly not in the context, state politely that it's not present in current records.

COLLEGE CONTEXT:
{context}

USER QUESTION: {user_query}
ANSWER:"""

    response = llm.invoke(system_prompt)

    # Maintain history
    chat_history.append({"role": "user", "content": user_query})
    chat_history.append({"role": "assistant", "content": response})

    return jsonify({"response": response})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)