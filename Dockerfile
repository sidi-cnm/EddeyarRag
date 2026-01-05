# 1. UTILISER UNE IMAGE DE BASE PYTHON LÉGÈRE
# Python 3.11 est une bonne version stable et slim réduit la taille de l'image.
FROM python:3.11-slim

# 2. DÉFINIR LE RÉPERTOIRE DE TRAVAIL
# Toutes les commandes suivantes seront exécutées à partir de ce répertoire /app
WORKDIR /app

# 3. COPIER LES DÉPENDANCES ET LES INSTALLER
# Nous copions d'abord le requirements.txt pour optimiser le cache de Docker.
# Si seul le code change, cette étape coûteuse n'est pas refaite.
COPY requirements.txt .

# Installer toutes les dépendances listées dans requirements.txt.
# --no-cache-dir réduit la taille finale de l'image.
RUN pip install --timeout 180 --no-cache-dir -r requirements.txt

# 4. COPIER LE RESTE DU CODE DE L'APPLICATION
# Copie tous les autres fichiers (app.py, modules, etc.) dans le conteneur.
COPY . .

# 5. EXPOSER LE PORT
# Informe Docker que le conteneur écoute sur le port 8000.
# (Note: l'accès réel est géré par la section ports dans docker-compose.yml)
EXPOSE 8000

# 6. COMMANDE DE DÉMARRAGE PAR DÉFAUT (Optionnel)
# Bien que le `docker-compose.yml` utilise la commande `command:` pour le développement
# avec --reload, il est bon de définir une commande de démarrage par défaut pour la production.
# CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]