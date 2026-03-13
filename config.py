import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'your-secret-key-here-change-in-production'
    SQLALCHEMY_DATABASE_URI = 'sqlite:///hospital.db'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    
    # Ganache Configuration
    GANACHE_URL = "http://127.0.0.1:7545"
    
    # Contract details (will be updated after deployment)
    CONTRACT_ADDRESS = None
    CONTRACT_ABI = None