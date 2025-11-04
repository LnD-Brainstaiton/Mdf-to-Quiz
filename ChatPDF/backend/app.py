import os
import shutil
import logging
from flask import Flask, request, jsonify
from flask_cors import CORS
from config import UPLOADS_FOLDER, VECTOR_STORES_FOLDER
from utils import process_and_index_pdf
from rag_chain import get_conversational_chain,  get_general_ai_chain 
from uuid import uuid4
from langchain.memory import ConversationBufferMemory

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler("app.log"), logging.StreamHandler()]
)

chat_sessions = {}
logger = logging.getLogger(__name__)
app = Flask(__name__)
CORS(app)

#generalo chat API Endpoint 
@app.route('/ai-solution', methods=['POST'])
def ai_solution_handler():
    data = request.json
    message = data.get('message')
    
    if not message:
        logger.warning("AI solution request with no message.")
        return jsonify({"error": "Message is required"}), 400
        
    logger.info(f"General AI request: '{message[:20]}...'")
    
    chain = get_general_ai_chain()
    
    try:
        response = chain.invoke({"question": message})
        ai_answer = response      
        logger.info("Successfully generated general AI response.")
        return jsonify({"answer": ai_answer})
    except Exception as e:
        logger.error(f"Error in general AI chain: {e}")
        return jsonify({"error": "Failed to generate AI response."}), 500
    
#PDF upload API Endpoint
@app.route('/upload', methods=['POST'])
def upload_handler():
    if 'files' not in request.files:
        logger.warning("Upload attempt with no files part.")
        return jsonify({"error": "No files part in the request"}), 400
    
    files = request.files.getlist('files')
    category = request.form.get('category')

    if not category:
        logger.warning("Upload attempt with no category specified.")
        return jsonify({"error": "No category specified"}), 400

    logger.info(f"Received {len(files)} file(s) for category '{category}'.")
    category_upload_path = os.path.join(UPLOADS_FOLDER, category)
    os.makedirs(category_upload_path, exist_ok=True)

    file_processed=False
    for file in files:
        if file and file.filename.lower().endswith('.pdf'):
            filepath = os.path.join(category_upload_path, file.filename)
            file.save(filepath)
            process_and_index_pdf(filepath, category)
            file_processed=True
    if file_processed:
        for session_id, session_data in list(chat_sessions.items()):
            if session_data.get("category") == category:
                logger.info(f"New PDF in '{category}'. Invalidating chain for session {session_id}.")
                session_data["chain"] = None        
    return jsonify({"message": f"Successfully handled files for category '{category}'"}), 200

#PDF delete API Endpoint
@app.route('/categories/<string:category>/documents/<string:filename>', methods=['DELETE'])
def delete_document_handler(category, filename):
    
    logger.info(f"Request to delete document '{filename}' from category '{category}'.")
    pdf_path = os.path.join(UPLOADS_FOLDER, category, filename)
    pdf_name_without_ext = os.path.splitext(filename)[0]
    vector_store_path = os.path.join(VECTOR_STORES_FOLDER, category, pdf_name_without_ext)
    pdf_deleted = False
    vector_store_deleted = False

    try:
        if os.path.exists(pdf_path):
            os.remove(pdf_path)
            pdf_deleted = True
            logger.info(f"Successfully deleted PDF file: {pdf_path}")
        else:
            logger.warning(f"PDF file not found, could not delete: {pdf_path}")

        if os.path.exists(vector_store_path):
            shutil.rmtree(vector_store_path)
            vector_store_deleted = True
            logger.info(f"Successfully deleted vector store: {vector_store_path}")
        else:
            logger.warning(f"Vector store not found, could not delete: {vector_store_path}")

        if not pdf_deleted and not vector_store_deleted:
            return jsonify({"error": "File and vector store not found."}), 404

        return jsonify({
            "message": f"Successfully deleted '{filename}' and its associated data.",
            "details": {
                "pdf_deleted": pdf_deleted,
                "vector_store_deleted": vector_store_deleted
            }
        }), 200

    except Exception as e:
        logger.error(f"Error deleting document '{filename}' from category '{category}': {e}", exc_info=True)
        return jsonify({"error": "An internal server error occurred during deletion."}), 500

#category get API Endpoint
@app.route('/categories', methods=['GET'])
def categories_handler():
    logger.info("Request received for listing categories.")
    if not os.path.exists(VECTOR_STORES_FOLDER):
        return jsonify({"categories": []}), 200
    categories = [d for d in os.listdir(VECTOR_STORES_FOLDER) if os.path.isdir(os.path.join(VECTOR_STORES_FOLDER, d))]
    return jsonify({"categories": categories}), 200

#category update API Endpoint
@app.route('/categories', methods=['POST'])
def create_category_handler():
    data = request.json
    category_name = data.get('name')

    if not category_name:
        logger.warning("Attempted to create a category without a name.")
        return jsonify({"error": "Category name is required"}), 400

    logger.info(f"Request to create category: '{category_name}'")

    os.makedirs(os.path.join(UPLOADS_FOLDER, category_name), exist_ok=True)
    os.makedirs(os.path.join(VECTOR_STORES_FOLDER, category_name), exist_ok=True)
    
    return jsonify({"message": f"Category '{category_name}' created successfully.", "category": {"name": category_name}}), 201

#category delete API Endpoint
@app.route('/categories/<category_id>', methods=['DELETE'])
def delete_category_handler(category_id):
    logger.info(f"Request to delete category: '{category_id}'")
    upload_path = os.path.join(UPLOADS_FOLDER, category_id)
    vector_store_path = os.path.join(VECTOR_STORES_FOLDER, category_id)

    try:
        if os.path.exists(upload_path):
            shutil.rmtree(upload_path)
        if os.path.exists(vector_store_path):
            shutil.rmtree(vector_store_path)
        
        logger.info(f"Successfully deleted category '{category_id}'.")
        return jsonify({"message": f"Category '{category_id}' deleted successfully."}), 200
    except Exception as e:
        logger.error(f"Error deleting category '{category_id}': {e}")
        return jsonify({"error": "Failed to delete category."}), 500
    
#Initialize chat API endpoint
@app.route('/chat/start', methods=['POST'])
def start_chat_session():
    try:
        data = request.json
        category = data.get('category')
        if not category:
            logger.warning("Chat start request missing 'category'.")
            return jsonify({"error": "Category is required"}), 400

        logger.info(f"Creating RAG chain for category: {category}")
        rag_chain = get_conversational_chain(category) 
        
        if not rag_chain:
            logger.error(f"Failed to create chain for category '{category}'. The creation function returned None.")
            return jsonify({"error": f"Could not initialize chat session for category '{category}'"}), 500

        memory = ConversationBufferMemory(
            return_messages=True, memory_key="chat_history", output_key="answer"
        )
        session_id = str(uuid4())
        chat_sessions[session_id] = {"chain": rag_chain, "memory": memory, "category":category}
        logger.info(f"Successfully started chat session {session_id} for category '{category}'.")
        return jsonify({"message": "Chat session started successfully", "session_id": session_id}), 201

    except Exception as e:
        logger.error(f"An unexpected error occurred in /chat/start: {e}", exc_info=True)
        return jsonify({"error": "An internal server error occurred."}), 500

#chat flow API endpoint
@app.route('/chat', methods=['POST'])
def chat_handler():
    data = request.json
    session_id = data.get('session_id')
    question = data.get('question')

    if not session_id or not question:
        return jsonify({"error": "session_id and question are required"}), 400

    session = chat_sessions.get(session_id)
    if not session:
        return jsonify({"error": "Invalid or expired session_id"}), 404

    memory = session["memory"]
    try:
        rag_chain = session.get("chain")
        if rag_chain is None:
            category = session["category"]
            logger.info(f"Chain for session {session_id} is stale. Rebuilding for category '{category}'...")
            rag_chain = get_conversational_chain(category)
            if not rag_chain:
                return jsonify({"error": "Failed to rebuild chat session after document update."}), 500
            session["chain"] = rag_chain  

        inputs = memory.load_memory_variables({})
        inputs['question'] = question

        result = rag_chain.invoke(inputs)

        answer = result.get("answer", "Error: No answer was generated.")
        source_documents = result.get("docs", [])

        sources = []
        if source_documents:
            unique_sources = {}
            for doc in source_documents:
                source_file = doc.metadata.get("source", "Unknown")
                page_num = doc.metadata.get("page")
                
                page_label = page_num + 1 if isinstance(page_num, int) else "N/A"
                source_key = f"{source_file}-p{page_label}"
                if source_key not in unique_sources:
                    unique_sources[source_key] = {
                        "source": os.path.basename(source_file),
                        "page": page_label
                    }
            sources = list(unique_sources.values())

        sources = list(unique_sources.values())
        memory.save_context({"question": question}, {"answer": answer})        
        logger.info(f"Responded in session {session_id}, found {len(sources)} sources.")
        logger.info(f"HERE IS {answer} and HERE IS {sources}")
        return jsonify({"answer": answer, "sources": sources})

    except Exception as e:
        logger.error(f"Error during chat in session {session_id}: {e}")
        return jsonify({"error": "Failed to generate response"}), 500
    
#API Endpoint
@app.route('/chat/history/<category_id>', methods=['GET'])
def get_chat_history_handler(category_id):
    logger.info(f"Placeholder: Request to get chat history for category '{category_id}'.")
    return jsonify([]), 200 
#API Endpoint
@app.route('/chat/history', methods=['POST'])
def save_chat_session_handler():
    data = request.json
    logger.info(f"Placeholder: Request to save chat session for category '{data.get('categoryId')}'.")
    return jsonify({"message": "Chat session saved (placeholder)."}), 201
#API Endpoint
@app.route('/chat/history/<session_id>', methods=['DELETE'])
def delete_chat_session_handler(session_id):
    logger.info(f"Placeholder: Request to delete chat session '{session_id}'.")
    return jsonify({"message": "Chat session deleted (placeholder)."}), 200

if __name__ == '__main__':
    logger.info("Starting Flask application...")
    app.run(host='0.0.0.0', port=5000, debug=True, threaded=False)