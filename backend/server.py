from fastapi import FastAPI, APIRouter, HTTPException, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from pydantic import BaseModel, EmailStr
from typing import Optional, List
from datetime import datetime, timedelta
import os
from pathlib import Path
import asyncpg
import uuid
import random
import hashlib
import boto3
from passlib.context import CryptContext
from cryptography.fernet import Fernet
import base64

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# PostgreSQL connection
DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql://inaiuser:Inai@20K5@localhost:5432/inaidb')
db_pool = None

# AWS S3 Configuration
S3_ACCESS_KEY = os.environ.get('S3_ACCESS_KEY', 'DO801UQ4KYX2ABVYJT4L')
S3_SECRET_KEY = os.environ.get('S3_SECRET_KEY', 'AWHAZ0GjOBFZY1jtK4vJle+6y7yzna2mmmZWypZ0b0k')
S3_BUCKET = os.environ.get('S3_BUCKET', 'inai-blob-storage')

s3_client = boto3.client(
    's3',
    aws_access_key_id=S3_ACCESS_KEY,
    aws_secret_access_key=S3_SECRET_KEY,
    region_name='ap-southeast-1'
)

# Encryption key (store this securely!)
ENCRYPTION_KEY = Fernet.generate_key()
cipher_suite = Fernet(ENCRYPTION_KEY)

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Create the main app
app = FastAPI(title="Inai Mobile API")

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Models
class EmailVerifyRequest(BaseModel):
    email: EmailStr

class OTPVerifyRequest(BaseModel):
    email: EmailStr
    otp: str

class MobileVerifyRequest(BaseModel):
    email: EmailStr
    mobile: str
    country_code: str

class ProfileCreateRequest(BaseModel):
    email: EmailStr
    username: str
    dob: str
    profile_photo_base64: Optional[str] = None

class PartnerConnectRequest(BaseModel):
    user_id: str
    partner_code: str

class CountdownUpdateRequest(BaseModel):
    user_id: str
    countdown_type: str
    custom_date: Optional[str] = None
    custom_title: Optional[str] = None

class TodoCreateRequest(BaseModel):
    user_id: str
    title: str
    description: Optional[str] = None
    date: str
    time: Optional[str] = None
    remind_before_days: int = 1
    emoji: Optional[str] = "🌸"

# Helper Functions
def generate_otp():
    return str(random.randint(10000, 99999))

def generate_partner_code():
    return ''.join(random.choices('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', k=8))

def encrypt_data(data: str) -> str:
    """Encrypt sensitive data"""
    encrypted = cipher_suite.encrypt(data.encode())
    return base64.b64encode(encrypted).decode()

def decrypt_data(encrypted_data: str) -> str:
    """Decrypt sensitive data"""
    decoded = base64.b64decode(encrypted_data.encode())
    return cipher_suite.decrypt(decoded).decode()

async def send_otp_email(email: str, otp: str):
    """Send OTP via email - placeholder for now"""
    print(f"OTP {otp} sent to {email}")
    return True

# Database initialization
async def init_db():
    global db_pool
    db_pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=10)
    
    # Create tables if they don't exist
    async with db_pool.acquire() as conn:
        # Users table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id UUID PRIMARY KEY,
                email VARCHAR(255) UNIQUE NOT NULL,
                username VARCHAR(100),
                mobile VARCHAR(50),
                country_code VARCHAR(10),
                dob DATE,
                profile_photo_base64 TEXT,
                partner_code VARCHAR(8) UNIQUE,
                partner_id UUID,
                created_at TIMESTAMP DEFAULT NOW(),
                mobile_verified_at TIMESTAMP,
                is_profile_complete BOOLEAN DEFAULT FALSE
            )
        ''')
        
        # OTPs table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS otps (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) NOT NULL,
                otp VARCHAR(5) NOT NULL,
                created_at TIMESTAMP DEFAULT NOW(),
                expires_at TIMESTAMP NOT NULL
            )
        ''')
        
        # Todos table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS todos (
                todo_id UUID PRIMARY KEY,
                user_id UUID REFERENCES users(user_id),
                title VARCHAR(255) NOT NULL,
                description TEXT,
                date DATE NOT NULL,
                time TIME,
                emoji VARCHAR(10),
                remind_before_days INTEGER DEFAULT 1,
                completed BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW()
            )
        ''')
        
        # Events table
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS events (
                event_id UUID PRIMARY KEY,
                user_id UUID REFERENCES users(user_id),
                type VARCHAR(50) NOT NULL,
                title VARCHAR(255) NOT NULL,
                date DATE NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )
        ''')

@app.on_event("startup")
async def startup():
    await init_db()

@app.on_event("shutdown")
async def shutdown():
    if db_pool:
        await db_pool.close()

# API Endpoints

@api_router.get("/")
async def root():
    return {"message": "Inai Mobile API", "status": "running"}

@api_router.post("/auth/verify-email")
async def verify_email(request: EmailVerifyRequest):
    try:
        async with db_pool.acquire() as conn:
            # Generate OTP
            otp = generate_otp()
            
            # Delete old OTPs for this email
            await conn.execute('DELETE FROM otps WHERE email = $1', request.email)
            
            # Store OTP
            expires_at = datetime.utcnow() + timedelta(minutes=10)
            await conn.execute(
                'INSERT INTO otps (email, otp, expires_at) VALUES ($1, $2, $3)',
                request.email, otp, expires_at
            )
            
            # Send OTP via email
            await send_otp_email(request.email, otp)
            
            return {
                "success": True,
                "message": "OTP sent to your email",
                "otp": otp  # Remove in production
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/auth/verify-otp")
async def verify_otp(request: OTPVerifyRequest):
    try:
        async with db_pool.acquire() as conn:
            # Find OTP
            row = await conn.fetchrow(
                'SELECT * FROM otps WHERE email = $1 ORDER BY created_at DESC LIMIT 1',
                request.email
            )
            
            if not row:
                raise HTTPException(status_code=404, detail="OTP not found")
            
            # Check if expired
            if datetime.utcnow() > row['expires_at']:
                raise HTTPException(status_code=400, detail="OTP expired")
            
            # Verify OTP
            if row['otp'] != request.otp:
                raise HTTPException(status_code=400, detail="Invalid OTP")
            
            # Delete OTP after successful verification
            await conn.execute('DELETE FROM otps WHERE email = $1', request.email)
            
            return {
                "success": True,
                "message": "Email verified successfully"
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/auth/verify-mobile")
async def verify_mobile(request: MobileVerifyRequest):
    try:
        async with db_pool.acquire() as conn:
            # Encrypt mobile number
            encrypted_mobile = encrypt_data(request.mobile)
            
            # Update or create user
            user = await conn.fetchrow('SELECT user_id FROM users WHERE email = $1', request.email)
            
            if user:
                await conn.execute(
                    'UPDATE users SET mobile = $1, country_code = $2, mobile_verified_at = $3 WHERE email = $4',
                    encrypted_mobile, request.country_code, datetime.utcnow(), request.email
                )
            else:
                await conn.execute(
                    'INSERT INTO users (user_id, email, mobile, country_code, mobile_verified_at) VALUES ($1, $2, $3, $4, $5)',
                    uuid.uuid4(), request.email, encrypted_mobile, request.country_code, datetime.utcnow()
                )
            
            return {
                "success": True,
                "message": "Mobile number verified"
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/auth/create-profile")
async def create_profile(request: ProfileCreateRequest):
    try:
        async with db_pool.acquire() as conn:
            user_id = uuid.uuid4()
            partner_code = generate_partner_code()
            
            # Check if user exists
            existing = await conn.fetchrow('SELECT user_id FROM users WHERE email = $1', request.email)
            
            if existing:
                await conn.execute('''
                    UPDATE users 
                    SET username = $1, dob = $2, profile_photo_base64 = $3, 
                        partner_code = $4, is_profile_complete = TRUE
                    WHERE email = $5
                ''', request.username, request.dob, request.profile_photo_base64, 
                   partner_code, request.email)
                user_id = existing['user_id']
            else:
                await conn.execute('''
                    INSERT INTO users (user_id, email, username, dob, profile_photo_base64, partner_code, is_profile_complete)
                    VALUES ($1, $2, $3, $4, $5, $6, TRUE)
                ''', user_id, request.email, request.username, request.dob, 
                   request.profile_photo_base64, partner_code)
            
            return {
                "success": True,
                "message": "Profile created successfully",
                "user_id": str(user_id),
                "partner_code": partner_code
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/partner/connect")
async def connect_partner(request: PartnerConnectRequest):
    try:
        async with db_pool.acquire() as conn:
            # Find partner by code
            partner = await conn.fetchrow(
                'SELECT user_id, username, profile_photo_base64, dob FROM users WHERE partner_code = $1',
                request.partner_code
            )
            
            if not partner:
                raise HTTPException(status_code=404, detail="Invalid partner code")
            
            # Check if partner already connected
            if await conn.fetchrow('SELECT partner_id FROM users WHERE user_id = $1 AND partner_id IS NOT NULL', 
                                  partner['user_id']):
                raise HTTPException(status_code=400, detail="Partner already connected")
            
            # Update both users
            await conn.execute(
                'UPDATE users SET partner_id = $1 WHERE user_id = $2',
                partner['user_id'], uuid.UUID(request.user_id)
            )
            
            await conn.execute(
                'UPDATE users SET partner_id = $1 WHERE user_id = $2',
                uuid.UUID(request.user_id), partner['user_id']
            )
            
            return {
                "success": True,
                "message": "Partner connected successfully",
                "partner": {
                    "user_id": str(partner['user_id']),
                    "username": partner['username'],
                    "profile_photo_base64": partner['profile_photo_base64'],
                    "dob": str(partner['dob'])
                }
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.get("/user/{user_id}")
async def get_user_profile(user_id: str):
    try:
        async with db_pool.acquire() as conn:
            user = await conn.fetchrow('SELECT * FROM users WHERE user_id = $1', uuid.UUID(user_id))
            
            if not user:
                raise HTTPException(status_code=404, detail="User not found")
            
            partner_info = None
            if user['partner_id']:
                partner = await conn.fetchrow(
                    'SELECT user_id, username, profile_photo_base64, dob FROM users WHERE user_id = $1',
                    user['partner_id']
                )
                if partner:
                    partner_info = dict(partner)
                    partner_info['user_id'] = str(partner_info['user_id'])
            
            user_dict = dict(user)
            user_dict['user_id'] = str(user_dict['user_id'])
            if user_dict['partner_id']:
                user_dict['partner_id'] = str(user_dict['partner_id'])
            
            return {
                "success": True,
                "user": user_dict,
                "partner": partner_info
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.get("/countdown/{user_id}")
async def get_countdown(user_id: str):
    try:
        async with db_pool.acquire() as conn:
            user = await conn.fetchrow('SELECT * FROM users WHERE user_id = $1', uuid.UUID(user_id))
            
            if not user:
                raise HTTPException(status_code=404, detail="User not found")
            
            partner = None
            if user['partner_id']:
                partner = await conn.fetchrow('SELECT * FROM users WHERE user_id = $1', user['partner_id'])
            
            today = datetime.utcnow().date()
            nearest_event = None
            min_days = float('inf')
            
            # Partner's birthday
            if partner and partner['dob']:
                partner_dob = partner['dob']
                next_birthday = partner_dob.replace(year=today.year)
                if next_birthday < today:
                    next_birthday = next_birthday.replace(year=today.year + 1)
                days_until = (next_birthday - today).days
                
                if days_until < min_days:
                    min_days = days_until
                    nearest_event = {
                        "type": "birthday",
                        "title": f"{partner.get('username', 'Partner')}'s Birthday",
                        "date": str(next_birthday),
                        "days_until": days_until
                    }
            
            # Check custom events
            events = await conn.fetch('SELECT * FROM events WHERE user_id = $1', uuid.UUID(user_id))
            for event in events:
                event_date = event['date']
                if event_date >= today:
                    days_until = (event_date - today).days
                    if days_until < min_days:
                        min_days = days_until
                        nearest_event = {
                            "type": event['type'],
                            "title": event['title'],
                            "date": str(event_date),
                            "days_until": days_until
                        }
            
            return {
                "success": True,
                "countdown": nearest_event
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/todos/create")
async def create_todo(request: TodoCreateRequest):
    try:
        async with db_pool.acquire() as conn:
            todo_id = uuid.uuid4()
            
            await conn.execute('''
                INSERT INTO todos (todo_id, user_id, title, description, date, time, emoji, remind_before_days)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ''', todo_id, uuid.UUID(request.user_id), request.title, request.description,
               request.date, request.time, request.emoji, request.remind_before_days)
            
            return {
                "success": True,
                "message": "Todo created successfully",
                "todo_id": str(todo_id)
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.get("/todos/{user_id}")
async def get_todos(user_id: str):
    try:
        async with db_pool.acquire() as conn:
            todos = await conn.fetch(
                'SELECT * FROM todos WHERE user_id = $1 ORDER BY date ASC',
                uuid.UUID(user_id)
            )
            
            todos_list = []
            for todo in todos:
                todo_dict = dict(todo)
                todo_dict['todo_id'] = str(todo_dict['todo_id'])
                todo_dict['user_id'] = str(todo_dict['user_id'])
                todo_dict['date'] = str(todo_dict['date'])
                if todo_dict['time']:
                    todo_dict['time'] = str(todo_dict['time'])
                todos_list.append(todo_dict)
            
            return {
                "success": True,
                "todos": todos_list
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api_router.post("/events/update-countdown")
async def update_countdown(request: CountdownUpdateRequest):
    try:
        async with db_pool.acquire() as conn:
            event_id = uuid.uuid4()
            title = request.custom_title or request.countdown_type.replace('_', ' ').title()
            
            await conn.execute('''
                INSERT INTO events (event_id, user_id, type, title, date)
                VALUES ($1, $2, $3, $4, $5)
            ''', event_id, uuid.UUID(request.user_id), request.countdown_type, 
               title, request.custom_date)
            
            return {
                "success": True,
                "message": "Countdown event updated"
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Include the router in the main app
app.include_router(api_router)

@app.get("/health")
async def health_check():
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}
