import os
import shutil
from langchain_community.document_loaders import TextLoader, PyPDFLoader, DirectoryLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma

DOCS_DIR = "./college_docs"
DB_DIR = "./college_db"
BATCH_SIZE = 32

def main():
    print(f"Loading documents from {DOCS_DIR}...")

    # Load text files with UTF-8 encoding
    txt_loader = DirectoryLoader(
        DOCS_DIR,
        glob="**/*.txt",
        loader_cls=TextLoader,
        loader_kwargs={"encoding": "utf-8"}
    )
    
    pdf_loader = DirectoryLoader(
        DOCS_DIR,
        glob="**/*.pdf",
        loader_cls=PyPDFLoader
    )

    txt_docs = txt_loader.load()
    try:
        pdf_docs = pdf_loader.load()
    except Exception:
        pdf_docs = []

    docs = txt_docs + pdf_docs
    print(f"Successfully loaded {len(docs)} files.")

    if not docs:
        print("No documents found in college_docs!")
        return

    # Split documents into chunks
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=800,
        chunk_overlap=100,
        separators=["\n\n", "\n", " ", ""]
    )
    chunks = text_splitter.split_documents(docs)
    print(f"Created {len(chunks)} text chunks.")

    # Remove existing vector database folder
    if os.path.exists(DB_DIR):
        print("Clearing old Chroma DB cache...")
        shutil.rmtree(DB_DIR, ignore_errors=True)

    print("Initializing embedding function and Chroma vector store...")
    embeddings = OllamaEmbeddings(
        model="nomic-embed-text",
        base_url="http://localhost:11434"
    )

    # Initialize persistent Chroma instance
    vectorstore = Chroma(
        persist_directory=DB_DIR,
        embedding_function=embeddings
    )

    # Insert documents in batches to avoid connection timeouts
    print("Generating embeddings and pushing to ChromaDB...")
    for i in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[i : i + BATCH_SIZE]
        vectorstore.add_documents(documents=batch)
        print(f"Processed chunks {i + 1} to {min(i + BATCH_SIZE, len(chunks))} of {len(chunks)}")

    print("🎉 Knowledge base rebuilt successfully in ./college_db!")

if __name__ == "__main__":
    main()