import os
import time
import requests
import asyncio
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from pymongo import MongoClient, UpdateOne
from qdrant_client import QdrantClient
from qdrant_client.http import models as rest_models
from langchain_mistralai import MistralAIEmbeddings
from apscheduler.schedulers.background import BackgroundScheduler

# --- 1. CONFIGURATION ---
MONGODB_URI = os.getenv("MONGODB_URI")
QDRANT_URL = os.getenv("QDRANT_URL")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY")
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY")
EMBEDDING_MODEL_NAME = os.getenv("EMBEDDING_MODEL_NAME", "mistral-embed")
QDRANT_COLLECTION_NAME = "eddeyar_ads"

# --- 2. INITIALISATION DES CLIENTS ---

# MongoDB
try:
    mongo_client = MongoClient(MONGODB_URI)
    mongo_db = mongo_client.get_database("test") 
    print("INFO: Client MongoDB initialisé.")
except Exception as e:
    print(f"ERREUR FATALE MongoDB: {e}")

# Qdrant Cloud
try:
    qdrant_client = QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)
    
    # Création de la collection si inexistante
    collections = qdrant_client.get_collections().collections
    if not any(c.name == QDRANT_COLLECTION_NAME for c in collections):
        print(f"INFO: Création de la collection '{QDRANT_COLLECTION_NAME}'...")
        qdrant_client.create_collection(
            collection_name=QDRANT_COLLECTION_NAME,
            vectors_config=rest_models.VectorParams(size=1024, distance=rest_models.Distance.COSINE)
        )
    print("INFO: Client Qdrant Cloud prêt.")
except Exception as e:
    print(f"ERREUR FATALE Qdrant: {e}")

# Mistral Embeddings
try:
    mistral_embeddings = MistralAIEmbeddings(model=EMBEDDING_MODEL_NAME, mistral_api_key=MISTRAL_API_KEY)
    print(f"INFO: Modèle Mistral {EMBEDDING_MODEL_NAME} prêt.")
except Exception as e:
    print(f"ERREUR FATALE Mistral: {e}")

# --- 3. MODÈLES ET UTILITAIRES ---

app = FastAPI(title="Eddeyar RAG API", version="1.2.0")

class QueryRequest(BaseModel):
    query: str

def get_lieux_map():
    """Récupère les noms des Wilayas/Moughataas depuis l'API Turso"""
    lieux_map = {}
    try:
        res = requests.get("https://eddeyar.com/fr/p/api/tursor/lieux", timeout=10)
        if res.status_code == 200:
            for item in res.json().get("data", []):
                lieux_map[str(item["id"])] = item["name"]
                # On pourrait boucler pour les sous-lieux ici si nécessaire
        return lieux_map
    except Exception as e:
        print(f"ATTENTION: Erreur lieux Turso: {e}")
        return {}

# --- 4. LOGIQUE D'INDEXATION ---

@app.post("/api/v1/index_annonces")
async def index_annonces():
    """Parcourt MongoDB et indexe les nouvelles annonces dans Qdrant"""
    try:
        lieux_map = get_lieux_map()
        collection_mongo = mongo_db["annonces"]
        
        # Filtre: Publié ET (isIndexed n'existe pas OU est False)
        query = {"isPublished": True, "$or": [{"isIndexed": {"$exists": False}}, {"isIndexed": False}]}
        annonces = list(collection_mongo.find(query))
        
        if not annonces:
            return {"status": "success", "message": "Déjà à jour.", "count": 0}

        print(f"INFO: Vectorisation de {len(annonces)} annonces...")
        
        textes_a_vectoriser = []
        for ann in annonces:
            nom_lieu = lieux_map.get(str(ann.get("lieuId", "")), "Inconnue")
            texte = (f"Titre: {ann.get('title', '')}. "
                     f"Lieu: {nom_lieu}. "
                     f"Prix: {ann.get('price', 'N/A')} MRU. "
                     f"Description: {ann.get('description', '')}")
            textes_a_vectoriser.append(texte)

        # Génération des embeddings via Mistral
        vecteurs = mistral_embeddings.embed_documents(textes_a_vectoriser)

        points = []
        ops_mongo = []
        timestamp_base = int(time.time())

        for i, (ann, vec) in enumerate(zip(annonces, vecteurs)):
            points.append(rest_models.PointStruct(
                id=timestamp_base + i,
                vector=vec,
                payload={
                    "annonce_id": str(ann["_id"]),
                    "title": ann.get("title"),
                    "image_url": ann.get("firstImagePath", ""),
                    "price": ann.get("price"),
                    "full_text": textes_a_vectoriser[i]
                }
            ))
            ops_mongo.append(UpdateOne({"_id": ann["_id"]}, {"$set": {"isIndexed": True}}))

        # Envoi groupé à Qdrant
        qdrant_client.upsert(collection_name=QDRANT_COLLECTION_NAME, points=points)
        # Marquage groupé dans MongoDB
        collection_mongo.bulk_write(ops_mongo)
        
        return {"status": "success", "new_indexed": len(points)}

    except Exception as e:
        print(f"ERREUR INDEXATION: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# --- 5. RECHERCHE RAG ---

@app.post("/api/v1/query_annonces")
async def query_annonces(request: QueryRequest):
    """Recherche sémantique bilingue"""
    try:
        query_vector = mistral_embeddings.embed_query(request.query)
        response = qdrant_client.query_points(
            collection_name=QDRANT_COLLECTION_NAME,
            query=query_vector,
            limit=5
        )
        
        results = [
            {"score": hit.score, "payload": hit.payload} 
            for hit in response.points
        ]
        
        return {"status": "success", "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur recherche: {e}")

# --- 6. AUTOMATISATION (SCHEDULER) ---

def run_automated_index():
    """Wrapper pour lancer l'indexation sans contexte de requête"""
    print(f"--- SCHEDULER: Début de l'indexation automatique ({time.ctime()}) ---")
    # On utilise asyncio car index_annonces est une fonction async
    asyncio.run(index_annonces())

@app.on_event("startup")
async def startup_event():
    """Initialise le scheduler au démarrage de l'app"""
    scheduler = BackgroundScheduler()
    # S'exécute toutes les 24 heures
    scheduler.add_job(run_automated_index, 'interval', hours=24)
    scheduler.start()
    print("INFO: Scheduler démarré (Intervalle: 24h).")

@app.get("/api/v1/health")
async def health():
    return {"status": "ok"}