from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, make_response
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from datetime import datetime
from config import Config
from blockchain import blockchain
from schema_blockchain import (
    SchemaBlockchain, initialize_default_schemas, schema_blockchain,
    DEFAULT_TEST_NAMES, DEFAULT_REPORT_TYPES, DEFAULT_VACCINE_NAMES, SEVERITY_LEVELS
)
from health_passport_blockchain import health_passport_blockchain
import json
import uuid
import os
import sqlite3
import qrcode
import io
import base64


app = Flask(__name__)
app.config.from_object(Config)

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# Initialize schema blockchain with defaults
initialize_default_schemas()

# Database Models
class User(UserMixin, db.Model):
    """Hospital staff and admin users"""
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    department = db.Column(db.String(100), nullable=False)
    employee_id = db.Column(db.String(50), unique=True, nullable=False)
    user_type = db.Column(db.String(20), default='staff')  # staff, admin, government, verifier
    is_approved = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    
    @property
    def is_admin(self):
        return self.user_type == 'admin'
    
    @property
    def is_government(self):
        return self.user_type == 'government'
    
    @property
    def is_verifier(self):
        return self.user_type == 'verifier'
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class PatientUser(UserMixin, db.Model):
    """Patient users for health passport portal"""
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=True)
    phone = db.Column(db.String(20), nullable=True)
    address = db.Column(db.Text, nullable=True)
    is_verified = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)
    
    def get_id(self):
        """Return unique identifier for Flask-Login"""
        return f"patient_{self.id}"
    
    @property
    def is_active(self):
        return True
    
    @property
    def is_authenticated(self):
        return True
    
    @property
    def is_anonymous(self):
        return False


class HealthPassportRequest(db.Model):
    """Health passport requests from patients"""
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.String(50), nullable=False)
    patient_user_id = db.Column(db.Integer, db.ForeignKey('patient_user.id'), nullable=False)
    schema_id = db.Column(db.String(100), nullable=False)
    schema_name = db.Column(db.String(200), nullable=False)
    purpose = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default='pending')  # pending, approved, rejected
    requested_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    processed_at = db.Column(db.DateTime, nullable=True)
    processed_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)
    
    patient_user = db.relationship('PatientUser', backref='passport_requests')
    processor = db.relationship('User', backref='processed_requests')


class IssuedHealthPassport(db.Model):
    """Issued health passports (local record)"""
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.String(50), nullable=False)
    patient_user_id = db.Column(db.Integer, db.ForeignKey('patient_user.id'), nullable=False)
    schema_id = db.Column(db.String(100), nullable=False)
    schema_name = db.Column(db.String(200), nullable=False)
    cryptographic_key = db.Column(db.String(100), unique=True, nullable=False)
    passport_data = db.Column(db.Text, nullable=False)  # JSON string
    verification_status = db.Column(db.String(20), nullable=False)  # passed, failed
    verification_details = db.Column(db.Text, nullable=True)  # JSON string
    issued_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    issued_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    
    patient_user = db.relationship('PatientUser', backref='health_passports')
    issuer = db.relationship('User', backref='issued_passports')


class APIKey(db.Model):
    """API Keys for external verification requests"""
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(64), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())



@login_manager.user_loader
def load_user(user_id):
    """Load user by ID - handles both regular users and patient users"""
    if user_id is None:
        return None
    
    # Convert to string to safely check prefix
    user_id_str = str(user_id)
    
    # Check if this is a patient user
    if user_id_str.startswith('patient_'):
        try:
            # Extract the numeric ID
            patient_numeric_id = user_id_str.split('_')[1]
            return PatientUser.query.get(int(patient_numeric_id))
        except (ValueError, IndexError, TypeError):
            return None
    else:
        # Regular user (staff, admin, government, verifier)
        try:
            return User.query.get(int(user_id_str))
        except (ValueError, TypeError):
            return None


# Decorators
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Admin access required.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function


def government_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_government:
            flash('Government access required.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function


def staff_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not isinstance(current_user, User):
            flash('Staff access required.', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def patient_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not isinstance(current_user, PatientUser):
            flash('Patient login required.', 'danger')
            return redirect(url_for('patient_login'))
        return f(*args, **kwargs)
    return decorated_function


def verifier_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not isinstance(current_user, User) or not current_user.is_verifier:
            flash('Verifier access required.', 'danger')
            return redirect(url_for('verifier_login'))
        return f(*args, **kwargs)
    return decorated_function


def api_key_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
        if not api_key:
            return jsonify({'error': 'API key is required'}), 401
        
        key_record = APIKey.query.filter_by(key=api_key, is_active=True).first()
        if not key_record:
            return jsonify({'error': 'Invalid or inactive API key'}), 401
        
        return f(*args, **kwargs)
    return decorated_function

def verify_patient_against_schema(patient_id, schema):
    """
    Verify patient records against schema requirements
    Returns: (status, details, data)
    """
    schema_type = schema['schema_type']
    allowed_values = schema.get('allowed_values', {})
    verification_details = {}
    collected_data = {}
    overall_status = 'passed'
    
    if schema_type == 'vaccination':
        # Get patient vaccinations
        all_vaccinations = blockchain.get_all_vaccination_records()
        patient_vaccinations = [v for v in all_vaccinations if v['patient_id'] == patient_id]
        
        if not patient_vaccinations:
            overall_status = 'failed'
            verification_details['vaccination'] = {
                'status': 'failed',
                'message': 'No vaccination records found'
            }
        else:
            # Check if required vaccines are present
            allowed_vaccines = allowed_values.get('vaccine_names', [])
            found_vaccines = [v['vaccine_name'] for v in patient_vaccinations]
            matched_vaccines = [v for v in patient_vaccinations if v['vaccine_name'] in allowed_vaccines]
            if matched_vaccines:
                verification_details['vaccination'] = {
                    'status': 'passed',
                    'message': f'Found {len(matched_vaccines)} matching vaccination(s)',
                    'vaccines': [v['vaccine_name'] for v in matched_vaccines]
                }
                collected_data['vaccinations'] = matched_vaccines
            else:
                overall_status = 'failed'
                verification_details['vaccination'] = {
                    'status': 'failed',
                    'message': 'No matching vaccinations found for required vaccines'
                }
        
        collected_data['all_vaccinations'] = patient_vaccinations
    
    elif schema_type == 'test_result':
        # Get patient test results
        all_tests = blockchain.get_all_test_results()
        patient_tests = [t for t in all_tests if t['patient_id'] == patient_id]
        
        if not patient_tests:
            overall_status = 'failed'
            verification_details['tests'] = {
                'status': 'failed',
                'message': 'No test records found'
            }
        else:
            allowed_tests = allowed_values.get('test_names', [])
            matched_tests = [t for t in patient_tests if t['test_name'] in allowed_tests]
            
            # Check severity - only pass if all matched tests are 'normal'
            if matched_tests:
                failed_tests = [t for t in matched_tests if t.get('severity', 'normal') != 'normal']
                
                if failed_tests:
                    overall_status = 'failed'
                    verification_details['tests'] = {
                        'status': 'failed',
                        'message': f'{len(failed_tests)} test(s) have abnormal/critical results',
                        'failed_tests': [t['test_name'] for t in failed_tests]
                    }
                else:
                    verification_details['tests'] = {
                        'status': 'passed',
                        'message': f'All {len(matched_tests)} test(s) are normal',
                        'tests': [t['test_name'] for t in matched_tests]
                    }
                
                collected_data['tests'] = matched_tests
            else:
                overall_status = 'failed'
                verification_details['tests'] = {
                    'status': 'failed',
                    'message': 'No matching test results found'
                }
        
        collected_data['all_tests'] = patient_tests
    
    elif schema_type == 'medical_report':
        # Get patient medical reports
        all_reports = blockchain.get_all_medical_reports()
        patient_reports = [r for r in all_reports if r['patient_id'] == patient_id]
        
        if not patient_reports:
            overall_status = 'failed'
            verification_details['reports'] = {
                'status': 'failed',
                'message': 'No medical reports found'
            }
        else:
            allowed_reports = allowed_values.get('report_types', [])
            matched_reports = [r for r in patient_reports if r['report_type'] in allowed_reports]
            
            # Check severity - only pass if latest reports are not critical
            if matched_reports:
                critical_reports = [r for r in matched_reports if r.get('severity', 'normal') == 'critical']
                
                if critical_reports:
                    overall_status = 'failed'
                    verification_details['reports'] = {
                        'status': 'failed',
                        'message': f'{len(critical_reports)} report(s) are marked as critical',
                        'critical_reports': [r['report_type'] for r in critical_reports]
                    }
                else:
                    verification_details['reports'] = {
                        'status': 'passed',
                        'message': f'{len(matched_reports)} report(s) verified',
                        'reports': [r['report_type'] for r in matched_reports]
                    }
                
                collected_data['reports'] = matched_reports
            else:
                overall_status = 'failed'
                verification_details['reports'] = {
                    'status': 'failed',
                    'message': 'No matching reports found'
                }
        
        collected_data['all_reports'] = patient_reports
    
    elif schema_type == 'general':
        # Get all records for general schema
        all_reports = blockchain.get_all_medical_reports()
        all_tests = blockchain.get_all_test_results()
        all_vaccinations = blockchain.get_all_vaccination_records()
        all_general = blockchain.get_all_general_records()
        
        patient_records = {
            'reports': [r for r in all_reports if r['patient_id'] == patient_id],
            'tests': [t for t in all_tests if t['patient_id'] == patient_id],
            'vaccinations': [v for v in all_vaccinations if v['patient_id'] == patient_id],
            'general': [g for g in all_general if g['patient_id'] == patient_id]
        }
        
        if any(patient_records.values()):
            verification_details['general'] = {
                'status': 'passed',
                'message': 'Records found'
            }
            collected_data = patient_records
        else:
            overall_status = 'failed'
            verification_details['general'] = {
                'status': 'failed',
                'message': 'No records found'
            }
    
    return overall_status, verification_details, collected_data


def generate_qr_code(data):
    """Generate QR code as base64 string"""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(json.dumps(data))
    qr.make(fit=True)
    
    img = qr.make_image(fill_color="black", back_color="white")
    
    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    
    img_str = base64.b64encode(buffer.getvalue()).decode()
    return f"data:image/png;base64,{img_str}"

# ============== STANDARD ROUTES ==============

@app.route('/')
def landing():
    return render_template('landing.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        user = User.query.filter_by(username=username).first()
        
        if user and user.check_password(password):
            if not user.is_approved and user.user_type == 'staff':
                flash('Your account is pending approval.', 'warning')
                return redirect(url_for('login'))
            
            login_user(user)
            flash('Login successful!', 'success')
            
            if user.is_admin:
                return redirect(url_for('admin_dashboard'))
            elif user.is_government:
                return redirect(url_for('gov_dashboard'))
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password.', 'danger')
    
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        full_name = request.form.get('full_name')
        department = request.form.get('department')
        employee_id = request.form.get('employee_id')
        
        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return redirect(url_for('register'))
        
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('register'))
        
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('register'))
        
        if User.query.filter_by(employee_id=employee_id).first():
            flash('Employee ID already registered.', 'danger')
            return redirect(url_for('register'))
        
        user = User(
            username=username,
            email=email,
            full_name=full_name,
            department=department,
            employee_id=employee_id,
            user_type='staff',
            is_approved=False
        )
        user.set_password(password)
        
        db.session.add(user)
        db.session.commit()
        
        flash('Registration successful! Please wait for admin approval.', 'success')
        return redirect(url_for('login'))
    
    return render_template('register.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('landing'))


@app.route('/patient/register', methods=['GET', 'POST'])
def patient_register():
    if current_user.is_authenticated:
        return redirect(url_for('patient_dashboard'))
    
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        full_name = request.form.get('full_name')
        phone = request.form.get('phone')
        
        # Validation
        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return redirect(url_for('patient_register'))
        
        # Check if patient ID exists in blockchain records
        all_reports = blockchain.get_all_medical_reports()
        all_tests = blockchain.get_all_test_results()
        all_vaccinations = blockchain.get_all_vaccination_records()
        
        patient_exists = any(
            r['patient_id'] == patient_id for r in all_reports + all_tests + all_vaccinations
        )
        
        if not patient_exists:
            flash('Patient ID not found in hospital records. Please contact the hospital.', 'danger')
            return redirect(url_for('patient_register'))
        
        if PatientUser.query.filter_by(patient_id=patient_id).first():
            flash('This Patient ID is already registered.', 'danger')
            return redirect(url_for('patient_register'))
        
        if PatientUser.query.filter_by(email=email).first():
            flash('This email is already registered.', 'danger')
            return redirect(url_for('patient_register'))
        
        # Get patient name from records
        patient_name = full_name
        for record in all_reports + all_tests + all_vaccinations:
            if record['patient_id'] == patient_id:
                patient_name = record.get('patient_name', full_name)
                break
        
        patient = PatientUser(
            patient_id=patient_id,
            email=email,
            full_name=patient_name,
            phone=phone,
            is_verified=True  # Auto-verify since patient ID exists in records
        )
        patient.set_password(password)
        
        db.session.add(patient)
        db.session.commit()
        
        flash('Registration successful! You can now login.', 'success')
        return redirect(url_for('patient_login'))
    
    return render_template('patient/register.html')


@app.route('/patient/login', methods=['GET', 'POST'])
def patient_login():
    if current_user.is_authenticated:
        if isinstance(current_user, PatientUser):
            return redirect(url_for('patient_dashboard'))
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        password = request.form.get('password')
        
        patient = PatientUser.query.filter_by(patient_id=patient_id).first()
        # if patient:
        #     for column in patient.__table__.columns:
        #         print(f"{column.name}: {getattr(patient, column.name)}")
        # else:
        #     print("No patient found.")
            
        if patient and patient.check_password(password):
            login_user(patient)
            flash('Login successful!', 'success')
            print(9)
            return redirect(url_for('patient_dashboard'))
        else:
            flash('Invalid Patient ID or password.', 'danger')
    
    return render_template('patient/login.html')


@app.route('/patient/dashboard')
@patient_required
def patient_dashboard():
    print(11)
    print(current_user.id)
    # Get patient's requests
    pending_requests = HealthPassportRequest.query.filter_by(
        patient_user_id=current_user.id,
        status='pending'
    ).count()
    print(22)
    # Get patient's passports
    passports = IssuedHealthPassport.query.filter_by(
        patient_user_id=current_user.id,
        is_active=True
    ).all()
    print(33)
    # Get patient's medical records summary
    all_reports = blockchain.get_all_medical_reports()
    all_tests = blockchain.get_all_test_results()
    all_vaccinations = blockchain.get_all_vaccination_records()
    
    records_summary = {
        'reports': len([r for r in all_reports if r['patient_id'] == current_user.patient_id]),
        'tests': len([t for t in all_tests if t['patient_id'] == current_user.patient_id]),
        'vaccinations': len([v for v in all_vaccinations if v['patient_id'] == current_user.patient_id])
    }
    
    return render_template('patient/dashboard.html',
                          pending_requests=pending_requests,
                          passports=passports,
                          records_summary=records_summary)


@app.route('/patient/apply-passport', methods=['GET', 'POST'])
@patient_required
def patient_apply_passport():
    if request.method == 'POST':
        schema_id = request.form.get('schema_id')
        purpose = request.form.get('purpose')
        
        # Get schema details
        schema = schema_blockchain.get_schema_by_id(schema_id)
        if not schema:
            flash('Invalid schema selected.', 'danger')
            return redirect(url_for('patient_apply_passport'))
        
        # Check if already has pending request for this schema
        existing = HealthPassportRequest.query.filter_by(
            patient_user_id=current_user.id,
            schema_id=schema_id,
            status='pending'
        ).first()
        
        if existing:
            flash('You already have a pending request for this schema.', 'warning')
            return redirect(url_for('patient_apply_passport'))
        
        # Create request
        passport_request = HealthPassportRequest(
            patient_id=current_user.patient_id,
            patient_user_id=current_user.id,
            schema_id=schema_id,
            schema_name=schema['schema_name'],
            purpose=purpose
        )
        
        db.session.add(passport_request)
        db.session.commit()
        
        flash('Health passport request submitted successfully!', 'success')
        return redirect(url_for('patient_dashboard'))
    
    # Get available schemas
    schemas = schema_blockchain.get_active_schemas()
    
    # Get existing requests
    existing_requests = HealthPassportRequest.query.filter_by(
        patient_user_id=current_user.id
    ).all()
    
    return render_template('patient/apply_passport.html',
                          schemas=schemas,
                          existing_requests=existing_requests)


@app.route('/patient/my-passports')
@patient_required
def patient_my_passports():
    passports = IssuedHealthPassport.query.filter_by(
        patient_user_id=current_user.id
    ).order_by(IssuedHealthPassport.issued_at.desc()).all()
    
    return render_template('patient/my_passports.html', passports=passports)


@app.route('/patient/passport/<int:passport_id>')
@patient_required
def patient_view_passport(passport_id):
    passport = IssuedHealthPassport.query.filter_by(
        id=passport_id,
        patient_user_id=current_user.id
    ).first_or_404()
    
    # Parse JSON data
    passport_data = json.loads(passport.passport_data)
    verification_details = json.loads(passport.verification_details) if passport.verification_details else {}
    
    return render_template('patient/view_passport.html',
                          passport=passport,
                          passport_data=passport_data,
                          verification_details=verification_details)


@app.route('/patient/passport/<int:passport_id>/qr')
@patient_required
def patient_generate_qr(passport_id):
    passport = IssuedHealthPassport.query.filter_by(
        id=passport_id,
        patient_user_id=current_user.id,
        is_active=True
    ).first_or_404()
    
    # Generate QR code data
    qr_data = {
        'patient_id': passport.patient_id,
        'cryptographic_key': passport.cryptographic_key,
        'schema_id': passport.schema_id,
        'schema_name': passport.schema_name,
        'verification_status': passport.verification_status,
        'issued_at': passport.issued_at.strftime('%Y-%m-%d %H:%M:%S')
    }
    
    qr_code_image = generate_qr_code(qr_data)
    
    return render_template('patient/qr_code.html',
                          passport=passport,
                          qr_code=qr_code_image,
                          qr_data=qr_data)


@app.route('/patient/requests')
@patient_required
def patient_requests():
    requests = HealthPassportRequest.query.filter_by(
        patient_user_id=current_user.id
    ).order_by(HealthPassportRequest.requested_at.desc()).all()
    
    return render_template('patient/requests.html', requests=requests)


# ============== STAFF PASSPORT MANAGEMENT ==============

@app.route('/staff/passport-requests')
@staff_required
def staff_passport_requests():
    pending_requests = HealthPassportRequest.query.filter_by(
        status='pending'
    ).order_by(HealthPassportRequest.requested_at.desc()).all()
    
    processed_requests = HealthPassportRequest.query.filter(
        HealthPassportRequest.status != 'pending'
    ).order_by(HealthPassportRequest.processed_at.desc()).limit(50).all()
    
    return render_template('staff/passport_requests.html',
                          pending_requests=pending_requests,
                          processed_requests=processed_requests)


@app.route('/staff/review-request/<int:request_id>', methods=['GET', 'POST'])
@staff_required
def staff_review_request(request_id):
    passport_request = HealthPassportRequest.query.get_or_404(request_id)
    
    if passport_request.status != 'pending':
        flash('This request has already been processed.', 'warning')
        return redirect(url_for('staff_passport_requests'))
    
    # Get schema
    schema = schema_blockchain.get_schema_by_id(passport_request.schema_id)
    if not schema:
        flash('Schema not found.', 'danger')
        return redirect(url_for('staff_passport_requests'))
    
    # Verify patient against schema
    status, details, data = verify_patient_against_schema(
        passport_request.patient_id, schema
    )
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        if action == 'approve':
            # Create health passport
            passport_data_json = json.dumps(data, default=str)
            verification_details_json = json.dumps(details, default=str)
            
            # Create in blockchain
            blockchain_entry = health_passport_blockchain.create_health_passport(
                patient_id=passport_request.patient_id,
                schema_id=passport_request.schema_id,
                passport_data=data,
                verification_status=status,
                issued_by=current_user.full_name
            )
            
            # Create local record
            issued_passport = IssuedHealthPassport(
                patient_id=passport_request.patient_id,
                patient_user_id=passport_request.patient_user_id,
                schema_id=passport_request.schema_id,
                schema_name=passport_request.schema_name,
                cryptographic_key=blockchain_entry['cryptographic_key'],
                passport_data=passport_data_json,
                verification_status=status,
                verification_details=verification_details_json,
                issued_by=current_user.id
            )
            
            db.session.add(issued_passport)
            
            # Update request
            passport_request.status = 'approved'
            passport_request.processed_at = datetime.now()
            passport_request.processed_by = current_user.id
            
            db.session.commit()
            
            flash(f'Health passport issued successfully! Verification: {status.upper()}', 'success')
            
        elif action == 'reject':
            reason = request.form.get('rejection_reason')
            passport_request.status = 'rejected'
            passport_request.processed_at = datetime.now()
            passport_request.processed_by = current_user.id
            passport_request.rejection_reason = reason
            
            db.session.commit()
            
            flash('Request rejected.', 'warning')
        
        return redirect(url_for('staff_passport_requests'))
    
    return render_template('staff/review_request.html',
                          passport_request=passport_request,
                          schema=schema,
                          verification_status=status,
                          verification_details=details,
                          patient_data=data)


# ============== VERIFIER MODULE ROUTES ==============

@app.route('/verifier/login', methods=['GET', 'POST'])
def verifier_login():
    if current_user.is_authenticated:
        if isinstance(current_user, User) and current_user.is_verifier:
            return redirect(url_for('verifier_dashboard'))
        return redirect(url_for('landing'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        user = User.query.filter_by(username=username, user_type='verifier').first()
        
        if user and user.check_password(password):
            login_user(user)
            flash('Login successful!', 'success')
            return redirect(url_for('verifier_dashboard'))
        else:
            flash('Invalid credentials.', 'danger')
    
    return render_template('verifier/login.html')


@app.route('/verifier/dashboard')
@verifier_required
def verifier_dashboard():
    stats = health_passport_blockchain.get_statistics()
    recent_verifications = []  # Could track verification history
    
    return render_template('verifier/dashboard.html', stats=stats)


@app.route('/verifier/scan')
@verifier_required
def verifier_scan():
    return render_template('verifier/scan.html')


@app.route('/verifier/verify', methods=['POST'])
@verifier_required
def verifier_verify():
    data = request.get_json()
    
    patient_id = data.get('patient_id')
    cryptographic_key = data.get('cryptographic_key')
    
    if not patient_id or not cryptographic_key:
        return jsonify({
            'success': False,
            'error': 'Patient ID and cryptographic key are required'
        }), 400
    
    # Verify in blockchain
    is_valid, passport = health_passport_blockchain.verify_passport(patient_id, cryptographic_key)
    
    if is_valid:
        return jsonify({
            'success': True,
            'is_valid': True,
            'patient_id': patient_id,
            'schema_id': passport['schema_id'],
            'verification_status': passport['verification_status'],
            'issued_at': passport['issued_at'],
            'issued_by': passport['issued_by'],
            'is_active': passport['is_active']
        })
    else:
        return jsonify({
            'success': True,
            'is_valid': False,
            'message': 'Invalid credentials or passport not found'
        })


@app.route('/verifier/result')
@verifier_required
def verifier_result():
    patient_id = request.args.get('patient_id')
    cryptographic_key = request.args.get('cryptographic_key')
    schema_id = request.args.get('schema_id')
    verification_status = request.args.get('verification_status')
    
    return render_template('verifier/verify_result.html',
                          patient_id=patient_id,
                          cryptographic_key=cryptographic_key,
                          schema_id=schema_id,
                          verification_status=verification_status)


# ============== API FOR VERIFICATION ==============

@app.route('/api/verify-passport', methods=['POST'])
def api_verify_passport():
    """Public API endpoint for verifying passports"""
    data = request.get_json()
    
    patient_id = data.get('patient_id')
    cryptographic_key = data.get('cryptographic_key')
    
    if not patient_id or not cryptographic_key:
        return jsonify({
            'success': False,
            'error': 'Patient ID and cryptographic key are required'
        }), 400
    
    is_valid, passport = health_passport_blockchain.verify_passport(patient_id, cryptographic_key)
    
    if is_valid:
        return jsonify({
            'success': True,
            'is_valid': True,
            'data': {
                'patient_id': patient_id,
                'schema_id': passport['schema_id'],
                'verification_status': passport['verification_status'],
                'issued_at': passport['issued_at'],
                'is_active': passport['is_active']
            }
        })
    else:
        return jsonify({
            'success': True,
            'is_valid': False
        })



@app.route('/dashboard')
@login_required
def dashboard():
    if isinstance(current_user, PatientUser):
        return redirect(url_for('patient_dashboard'))
    
    stats = blockchain.get_stats()
    connected = blockchain.is_connected()
    
    # Get pending passport requests count
    pending_requests = HealthPassportRequest.query.filter_by(status='pending').count()
    
    return render_template('dashboard.html', 
                          stats=stats, 
                          connected=connected,
                          pending_passport_requests=pending_requests)


@app.route('/add_report', methods=['GET', 'POST'])
@login_required
def add_report():
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        patient_name = request.form.get('patient_name')
        report_type = request.form.get('report_type')
        report_data = request.form.get('report_data')
        diagnosis = request.form.get('diagnosis')
        severity = request.form.get('severity')
        doctor_name = request.form.get('doctor_name')
        
        success, result = blockchain.add_medical_report(
            patient_id, patient_name, report_type,
            report_data, diagnosis, severity, doctor_name
        )
        
        if success:
            flash(f'Medical report added successfully! Transaction: {result[:20]}...', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash(f'Error adding report: {result}', 'danger')
    
    # Get schema-defined report types
    schemas = schema_blockchain.get_schemas_by_type('medical_report')
    report_types = DEFAULT_REPORT_TYPES
    if schemas:
        allowed_values = schemas[-1].get('allowed_values', {})
        report_types = allowed_values.get('report_types', DEFAULT_REPORT_TYPES)
    
    return render_template('add_report.html', 
                          schemas=schemas, 
                          report_types=report_types,
                          severity_levels=SEVERITY_LEVELS)


@app.route('/add_test', methods=['GET', 'POST'])
@login_required
def add_test():
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        patient_name = request.form.get('patient_name')
        
        # Handle multiple tests
        test_names = request.form.getlist('test_name[]')
        test_results = request.form.getlist('test_result[]')
        normal_ranges = request.form.getlist('normal_range[]')
        severities = request.form.getlist('severity[]')
        remarks_list = request.form.getlist('remarks[]')
        
        if not test_names:
            # Single test mode (fallback)
            test_name = request.form.get('test_name')
            test_result = request.form.get('test_result')
            normal_range = request.form.get('normal_range')
            severity = request.form.get('severity')
            remarks = request.form.get('remarks') or ''
            
            success, result = blockchain.add_test_result(
                patient_id, patient_name, test_name,
                test_result, normal_range, severity, remarks
            )
            
            if success:
                flash(f'Test result added successfully! Transaction: {result[:20]}...', 'success')
                return redirect(url_for('dashboard'))
            else:
                flash(f'Error adding test result: {result}', 'danger')
        else:
            # Multiple tests mode
            tests = []
            for i in range(len(test_names)):
                if test_names[i]:  # Skip empty entries
                    tests.append({
                        'test_name': test_names[i],
                        'test_result': test_results[i] if i < len(test_results) else '',
                        'normal_range': normal_ranges[i] if i < len(normal_ranges) else '',
                        'severity': severities[i] if i < len(severities) else 'normal',
                        'remarks': remarks_list[i] if i < len(remarks_list) else ''
                    })
            
            if tests:
                success, results = blockchain.add_multiple_test_results(
                    patient_id, patient_name, tests
                )
                
                successful_tests = sum(1 for r in results if r['success'])
                failed_tests = len(results) - successful_tests
                
                if success:
                    flash(f'{successful_tests} test(s) added successfully!', 'success')
                else:
                    flash(f'{successful_tests} test(s) added, {failed_tests} failed.', 'warning')
                
                return redirect(url_for('dashboard'))
    
    # Get schema-defined test names
    schemas = schema_blockchain.get_schemas_by_type('test_result')
    test_names = DEFAULT_TEST_NAMES
    if schemas:
        allowed_values = schemas[-1].get('allowed_values', {})
        test_names = allowed_values.get('test_names', DEFAULT_TEST_NAMES)
    
    return render_template('add_test.html', 
                          schemas=schemas, 
                          test_names=test_names,
                          severity_levels=SEVERITY_LEVELS)

@app.route('/api/schema/allowed_values/<schema_type>')
@login_required
def get_schema_allowed_values(schema_type):
    """Get allowed values for a schema type"""
    schemas = schema_blockchain.get_schemas_by_type(schema_type)
    
    if schema_type == 'test_result':
        default_values = {
            'test_names': DEFAULT_TEST_NAMES,
            'severity_levels': SEVERITY_LEVELS
        }
    elif schema_type == 'medical_report':
        default_values = {
            'report_types': DEFAULT_REPORT_TYPES,
            'severity_levels': SEVERITY_LEVELS
        }
    elif schema_type == 'vaccination':
        default_values = {
            'vaccine_names': DEFAULT_VACCINE_NAMES,
            'dose_numbers': ["1st Dose", "2nd Dose", "3rd Dose (Booster)", "4th Dose (Booster 2)", "Single Dose", "Annual"]
        }
    else:
        default_values = {}
    
    if schemas:
        allowed_values = schemas[-1].get('allowed_values', default_values)
    else:
        allowed_values = default_values
    
    return jsonify({
        'success': True,
        'allowed_values': allowed_values
    })

@app.route('/add_vaccination', methods=['GET', 'POST'])
@login_required
def add_vaccination():
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        patient_name = request.form.get('patient_name')
        vaccine_name = request.form.get('vaccine_name')
        batch_number = request.form.get('batch_number')
        dose_number = request.form.get('dose_number')
        next_due_date = request.form.get('next_due_date')
        
        success, result = blockchain.add_vaccination_record(
            patient_id, patient_name, vaccine_name,
            batch_number, dose_number, next_due_date
        )
        
        if success:
            flash(f'Vaccination record added successfully! Transaction: {result[:20]}...', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash(f'Error adding vaccination: {result}', 'danger')
    
    schemas = schema_blockchain.get_schemas_by_type('vaccination')
    return render_template('add_vaccination.html', schemas=schemas)


@app.route('/add_general', methods=['GET', 'POST'])
@login_required
def add_general():
    if request.method == 'POST':
        patient_id = request.form.get('patient_id')
        patient_name = request.form.get('patient_name')
        record_type = request.form.get('record_type')
        record_data = request.form.get('record_data')
        
        success, result = blockchain.add_general_record(
            patient_id, patient_name, record_type, record_data
        )
        
        if success:
            flash(f'General record added successfully! Transaction: {result[:20]}...', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash(f'Error adding record: {result}', 'danger')
    
    schemas = schema_blockchain.get_schemas_by_type('general')
    return render_template('add_general.html', schemas=schemas)


@app.route('/view_records')
@login_required
def view_records():
    record_type = request.args.get('type', 'reports')
    
    if record_type == 'reports':
        records = blockchain.get_all_medical_reports()
    elif record_type == 'tests':
        records = blockchain.get_all_test_results()
    elif record_type == 'vaccinations':
        records = blockchain.get_all_vaccination_records()
    else:
        records = blockchain.get_all_general_records()
    
    return render_template('view_records.html', records=records, record_type=record_type)


# ============== ADMIN ROUTES ==============

@app.route('/admin')
@login_required
@admin_required
def admin_dashboard():
    stats = blockchain.get_stats()
    pending_users = User.query.filter_by(is_approved=False, user_type='staff').all()
    total_users = User.query.filter(User.user_type != 'admin').count()
    approved_users = User.query.filter_by(is_approved=True, user_type='staff').count()
    connected = blockchain.is_connected()
    
    # API Keys count
    api_keys_count = APIKey.query.filter_by(is_active=True).count()
    
    return render_template('admin_dashboard.html', 
                          stats=stats, 
                          pending_users=pending_users,
                          total_users=total_users,
                          approved_users=approved_users,
                          api_keys_count=api_keys_count,
                          connected=connected)


@app.route('/admin/approve/<int:user_id>')
@login_required
@admin_required
def approve_user(user_id):
    user = User.query.get_or_404(user_id)
    user.is_approved = True
    db.session.commit()
    flash(f'User {user.username} has been approved.', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/reject/<int:user_id>')
@login_required
@admin_required
def reject_user(user_id):
    user = User.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash(f'User {user.username} has been rejected and removed.', 'warning')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    users = User.query.filter(User.user_type != 'admin').all()
    return render_template('admin_users.html', users=users)


@app.route('/admin/all_records')
@login_required
@admin_required
def admin_all_records():
    reports = blockchain.get_all_medical_reports()
    tests = blockchain.get_all_test_results()
    vaccinations = blockchain.get_all_vaccination_records()
    general = blockchain.get_all_general_records()
    
    return render_template('admin_all_records.html',
                          reports=reports,
                          tests=tests,
                          vaccinations=vaccinations,
                          general=general)


@app.route('/admin/api_keys')
@login_required
@admin_required
def admin_api_keys():
    api_keys = APIKey.query.all()
    return render_template('admin_api_keys.html', api_keys=api_keys)


@app.route('/admin/api_keys/create', methods=['POST'])
@login_required
@admin_required
def create_api_key():
    name = request.form.get('name')
    if not name:
        flash('API key name is required.', 'danger')
        return redirect(url_for('admin_api_keys'))
    
    key = str(uuid.uuid4()).replace('-', '') + str(uuid.uuid4()).replace('-', '')[:32]
    
    api_key = APIKey(
        key=key,
        name=name,
        created_by=current_user.id
    )
    db.session.add(api_key)
    db.session.commit()
    
    flash(f'API Key created: {key}', 'success')
    return redirect(url_for('admin_api_keys'))


@app.route('/admin/api_keys/toggle/<int:key_id>')
@login_required
@admin_required
def toggle_api_key(key_id):
    api_key = APIKey.query.get_or_404(key_id)
    api_key.is_active = not api_key.is_active
    db.session.commit()
    
    status = 'activated' if api_key.is_active else 'deactivated'
    flash(f'API Key {status}.', 'success')
    return redirect(url_for('admin_api_keys'))


# ============== GOVERNMENT ROUTES ==============

@app.route('/government')
@login_required
@government_required
def gov_dashboard():
    schemas = schema_blockchain.get_active_schemas()
    all_blocks = schema_blockchain.get_all_blocks()
    is_valid = schema_blockchain.validate_blockchain()
    
    stats = {
        'total_schemas': len(schemas),
        'total_blocks': len(all_blocks),
        'vaccination_schemas': len(schema_blockchain.get_schemas_by_type('vaccination')),
        'test_schemas': len(schema_blockchain.get_schemas_by_type('test_result')),
        'report_schemas': len(schema_blockchain.get_schemas_by_type('medical_report')),
        'general_schemas': len(schema_blockchain.get_schemas_by_type('general'))
    }
    
    return render_template('gov_dashboard.html', 
                          schemas=schemas, 
                          stats=stats, 
                          is_valid=is_valid)


@app.route('/government/schemas')
@login_required
@government_required
def gov_schemas():
    schema_type = request.args.get('type', 'all')
    
    if schema_type == 'all':
        schemas = schema_blockchain.get_active_schemas()
    else:
        schemas = schema_blockchain.get_schemas_by_type(schema_type)
    
    return render_template('gov_schemas.html', schemas=schemas, current_type=schema_type)


@app.route('/government/schemas/add', methods=['GET', 'POST'])
@login_required
@government_required
def gov_add_schema():
    if request.method == 'POST':
        schema_id = request.form.get('schema_id')
        schema_name = request.form.get('schema_name')
        schema_type = request.form.get('schema_type')
        description = request.form.get('description')
        
        # Parse required fields from form
        field_names = request.form.getlist('field_name[]')
        field_types = request.form.getlist('field_type[]')
        field_required = request.form.getlist('field_required[]')
        field_descriptions = request.form.getlist('field_description[]')
        
        required_fields = []
        for i in range(len(field_names)):
            if field_names[i]:
                required_fields.append({
                    'field_name': field_names[i],
                    'field_type': field_types[i] if i < len(field_types) else 'string',
                    'required': str(i) in field_required,
                    'description': field_descriptions[i] if i < len(field_descriptions) else ''
                })
        
        # Parse allowed values
        allowed_values = {}
        
        # Test names for test_result
        test_names = request.form.getlist('allowed_values_test_names[]')
        if test_names:
            allowed_values['test_names'] = test_names
        
        # Report types for medical_report
        report_types = request.form.getlist('allowed_values_report_types[]')
        if report_types:
            allowed_values['report_types'] = report_types
        
        # Vaccine names for vaccination
        vaccine_names = request.form.getlist('allowed_values_vaccine_names[]')
        if vaccine_names:
            allowed_values['vaccine_names'] = vaccine_names
        
        # Add severity levels for test_result and medical_report
        if schema_type in ['test_result', 'medical_report']:
            allowed_values['severity_levels'] = SEVERITY_LEVELS
        
        # Check if schema ID already exists
        existing = schema_blockchain.get_schema_by_id(schema_id)
        if existing:
            flash('Schema ID already exists. Please use a unique ID.', 'danger')
            return redirect(url_for('gov_add_schema'))
        
        # Create the schema
        block = schema_blockchain.create_block(
            schema_id=schema_id,
            schema_name=schema_name,
            schema_type=schema_type,
            required_fields=required_fields,
            description=description,
            created_by=current_user.full_name,
            version="1.0",
            allowed_values=allowed_values
        )
        
        flash(f'Schema "{schema_name}" created successfully!', 'success')
        return redirect(url_for('gov_schemas'))
    
    # Pass default values to template
    return render_template('gov_add_schema.html',
                          test_names=DEFAULT_TEST_NAMES,
                          report_types=DEFAULT_REPORT_TYPES,
                          vaccine_names=DEFAULT_VACCINE_NAMES)


@app.route('/government/schemas/edit/<schema_id>', methods=['GET', 'POST'])
@login_required
@government_required
def gov_edit_schema(schema_id):
    schema = schema_blockchain.get_schema_by_id(schema_id)
    if not schema:
        flash('Schema not found.', 'danger')
        return redirect(url_for('gov_schemas'))
    
    if request.method == 'POST':
        schema_name = request.form.get('schema_name')
        description = request.form.get('description')
        
        # Parse required fields from form
        field_names = request.form.getlist('field_name[]')
        field_types = request.form.getlist('field_type[]')
        field_required = request.form.getlist('field_required[]')
        field_descriptions = request.form.getlist('field_description[]')
        
        required_fields = []
        for i in range(len(field_names)):
            if field_names[i]:
                required_fields.append({
                    'field_name': field_names[i],
                    'field_type': field_types[i] if i < len(field_types) else 'string',
                    'required': str(i) in field_required,
                    'description': field_descriptions[i] if i < len(field_descriptions) else ''
                })
        
        # Update the schema
        block = schema_blockchain.update_schema(
            schema_id=schema_id,
            schema_name=schema_name,
            required_fields=required_fields,
            description=description,
            updated_by=current_user.full_name
        )
        
        flash(f'Schema "{schema_name}" updated successfully!', 'success')
        return redirect(url_for('gov_schemas'))
    
    return render_template('gov_edit_schema.html', schema=schema)


@app.route('/government/schemas/toggle/<schema_id>')
@login_required
@government_required
def gov_toggle_schema(schema_id):
    schema = schema_blockchain.get_schema_by_id(schema_id)
    if not schema:
        flash('Schema not found.', 'danger')
        return redirect(url_for('gov_schemas'))
    
    if schema.get('is_active', True):
        schema_blockchain.deactivate_schema(schema_id, current_user.full_name)
        flash('Schema deactivated.', 'warning')
    else:
        schema_blockchain.activate_schema(schema_id, current_user.full_name)
        flash('Schema activated.', 'success')
    
    return redirect(url_for('gov_schemas'))


@app.route('/government/schemas/history/<schema_id>')
@login_required
@government_required
def gov_schema_history(schema_id):
    history = schema_blockchain.get_schema_history(schema_id)
    schema = schema_blockchain.get_schema_by_id(schema_id)
    return render_template('gov_schema_history.html', history=history, schema=schema)


@app.route('/government/blockchain')
@login_required
@government_required
def gov_blockchain():
    blocks = schema_blockchain.get_all_blocks()
    is_valid = schema_blockchain.validate_blockchain()
    return render_template('gov_blockchain.html', blocks=blocks, is_valid=is_valid)


# ============== API ROUTES (For External Verification) ==============

@app.route('/api/v1/verify/patient/<patient_id>', methods=['GET'])
@api_key_required
def api_verify_patient(patient_id):
    """
    API endpoint to verify patient records against schemas
    Returns all patient data formatted according to active schemas
    """
    try:
        # Get all records for this patient
        all_reports = blockchain.get_all_medical_reports()
        all_tests = blockchain.get_all_test_results()
        all_vaccinations = blockchain.get_all_vaccination_records()
        all_general = blockchain.get_all_general_records()
        
        # Filter by patient ID
        patient_reports = [r for r in all_reports if r['patient_id'] == patient_id]
        patient_tests = [t for t in all_tests if t['patient_id'] == patient_id]
        patient_vaccinations = [v for v in all_vaccinations if v['patient_id'] == patient_id]
        patient_general = [g for g in all_general if g['patient_id'] == patient_id]
        
        if not any([patient_reports, patient_tests, patient_vaccinations, patient_general]):
            return jsonify({
                'success': False,
                'error': 'Patient not found',
                'patient_id': patient_id
            }), 404
        
        # Get active schemas
        vaccination_schema = schema_blockchain.get_schemas_by_type('vaccination')
        test_schema = schema_blockchain.get_schemas_by_type('test_result')
        report_schema = schema_blockchain.get_schemas_by_type('medical_report')
        general_schema = schema_blockchain.get_schemas_by_type('general')
        
        # Format vaccination records according to schema
        formatted_vaccinations = []
        for v in patient_vaccinations:
            formatted = {
                'patient_name': v.get('patient_name'),
                'patient_id': v.get('patient_id'),
                'vaccine_name': v.get('vaccine_name'),
                'dose_number': v.get('dose_number'),
                'batch_number': v.get('batch_number'),
                'vaccination_date': v.get('timestamp'),
                'next_due_date': v.get('next_due_date'),
                'blockchain_verified': True,
                'record_id': v.get('id')
            }
            formatted_vaccinations.append(formatted)
        
        # Format test records
        formatted_tests = []
        for t in patient_tests:
            formatted = {
                'patient_name': t.get('patient_name'),
                'patient_id': t.get('patient_id'),
                'test_name': t.get('test_name'),
                'test_result': t.get('test_result'),
                'normal_range': t.get('normal_range'),
                'test_date': t.get('timestamp'),
                'remarks': t.get('remarks'),
                'blockchain_verified': True,
                'record_id': t.get('id')
            }
            formatted_tests.append(formatted)
        
        # Format medical reports
        formatted_reports = []
        for r in patient_reports:
            formatted = {
                'patient_name': r.get('patient_name'),
                'patient_id': r.get('patient_id'),
                'report_type': r.get('report_type'),
                'report_data': r.get('report_data'),
                'diagnosis': r.get('diagnosis'),
                'doctor_name': r.get('doctor_name'),
                'report_date': r.get('timestamp'),
                'blockchain_verified': True,
                'record_id': r.get('id')
            }
            formatted_reports.append(formatted)
        
        # Format general records
        formatted_general = []
        for g in patient_general:
            formatted = {
                'patient_name': g.get('patient_name'),
                'patient_id': g.get('patient_id'),
                'record_type': g.get('record_type'),
                'record_data': g.get('record_data'),
                'record_date': g.get('timestamp'),
                'blockchain_verified': True,
                'record_id': g.get('id')
            }
            formatted_general.append(formatted)
        
        # Get latest records for quick summary
        latest_vaccination = formatted_vaccinations[-1] if formatted_vaccinations else None
        latest_test = formatted_tests[-1] if formatted_tests else None
        latest_report = formatted_reports[-1] if formatted_reports else None
        
        response = {
            'success': True,
            'patient_id': patient_id,
            'patient_name': (patient_reports[0]['patient_name'] if patient_reports else
                           patient_tests[0]['patient_name'] if patient_tests else
                           patient_vaccinations[0]['patient_name'] if patient_vaccinations else
                           patient_general[0]['patient_name'] if patient_general else 'Unknown'),
            'verification_timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'blockchain_verified': True,
            'summary': {
                'total_vaccinations': len(formatted_vaccinations),
                'total_tests': len(formatted_tests),
                'total_reports': len(formatted_reports),
                'total_general_records': len(formatted_general)
            },
            'latest_records': {
                'vaccination': latest_vaccination,
                'test_result': latest_test,
                'medical_report': latest_report
            },
            'all_records': {
                'vaccinations': formatted_vaccinations,
                'test_results': formatted_tests,
                'medical_reports': formatted_reports,
                'general_records': formatted_general
            },
            'applied_schemas': {
                'vaccination_schema': vaccination_schema[0]['schema_name'] if vaccination_schema else None,
                'test_result_schema': test_schema[0]['schema_name'] if test_schema else None,
                'medical_report_schema': report_schema[0]['schema_name'] if report_schema else None,
                'general_schema': general_schema[0]['schema_name'] if general_schema else None
            }
        }
        
        return jsonify(response), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/v1/verify/vaccination/<patient_id>', methods=['GET'])
@api_key_required
def api_verify_vaccination(patient_id):
    """
    API endpoint to verify vaccination records for a patient
    Returns vaccination data formatted according to active vaccination schema
    """
    try:
        all_vaccinations = blockchain.get_all_vaccination_records()
        patient_vaccinations = [v for v in all_vaccinations if v['patient_id'] == patient_id]
        
        if not patient_vaccinations:
            return jsonify({
                'success': False,
                'error': 'No vaccination records found for this patient',
                'patient_id': patient_id
            }), 404
        
        # Get active vaccination schema
        vaccination_schema = schema_blockchain.get_schemas_by_type('vaccination')
        schema = vaccination_schema[0] if vaccination_schema else None
        
        # Format according to schema
        formatted_records = []
        for v in patient_vaccinations:
            formatted = {
                'patient_name': v.get('patient_name'),
                'patient_id': v.get('patient_id'),
                'vaccine_name': v.get('vaccine_name'),
                'dose_number': v.get('dose_number'),
                'batch_number': v.get('batch_number'),
                'vaccination_date': v.get('timestamp'),
                'next_due_date': v.get('next_due_date'),
                'blockchain_verified': True,
                'blockchain_address': v.get('added_by')
            }
            formatted_records.append(formatted)
        
        # Get latest vaccination
        latest = formatted_records[-1] if formatted_records else None
        
        response = {
            'success': True,
            'patient_id': patient_id,
            'patient_name': patient_vaccinations[0]['patient_name'],
            'schema_applied': schema['schema_name'] if schema else 'Default',
            'schema_version': schema['version'] if schema else '1.0',
            'total_vaccinations': len(formatted_records),
            'latest_vaccination': latest,
            'all_vaccinations': formatted_records,
            'verification_timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'blockchain_verified': True
        }
        
        return jsonify(response), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/v1/verify/test/<patient_id>', methods=['GET'])
@api_key_required
def api_verify_test(patient_id):
    """
    API endpoint to verify test results for a patient
    """
    try:
        all_tests = blockchain.get_all_test_results()
        patient_tests = [t for t in all_tests if t['patient_id'] == patient_id]
        
        if not patient_tests:
            return jsonify({
                'success': False,
                'error': 'No test results found for this patient',
                'patient_id': patient_id
            }), 404
        
        # Get active test schema
        test_schema = schema_blockchain.get_schemas_by_type('test_result')
        schema = test_schema[0] if test_schema else None
        
        formatted_records = []
        for t in patient_tests:
            formatted = {
                'patient_name': t.get('patient_name'),
                'patient_id': t.get('patient_id'),
                'test_name': t.get('test_name'),
                'test_result': t.get('test_result'),
                'normal_range': t.get('normal_range'),
                'test_date': t.get('timestamp'),
                'remarks': t.get('remarks'),
                'blockchain_verified': True
            }
            formatted_records.append(formatted)
        
        latest = formatted_records[-1] if formatted_records else None
        
        response = {
            'success': True,
            'patient_id': patient_id,
            'patient_name': patient_tests[0]['patient_name'],
            'schema_applied': schema['schema_name'] if schema else 'Default',
            'schema_version': schema['version'] if schema else '1.0',
            'total_tests': len(formatted_records),
            'latest_test': latest,
            'all_tests': formatted_records,
            'verification_timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'blockchain_verified': True
        }
        
        return jsonify(response), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/v1/schemas', methods=['GET'])
@api_key_required
def api_get_schemas():
    """
    API endpoint to get all active schemas
    """
    try:
        schemas = schema_blockchain.get_active_schemas()
        
        formatted_schemas = []
        for s in schemas:
            formatted_schemas.append({
                'schema_id': s['schema_id'],
                'schema_name': s['schema_name'],
                'schema_type': s['schema_type'],
                'required_fields': s['required_fields'],
                'description': s['description'],
                'version': s['version'],
                'is_active': s.get('is_active', True)
            })
        
        return jsonify({
            'success': True,
            'total_schemas': len(formatted_schemas),
            'schemas': formatted_schemas
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/v1/schemas/<schema_type>', methods=['GET'])
@api_key_required
def api_get_schema_by_type(schema_type):
    """
    API endpoint to get schemas by type
    """
    try:
        schemas = schema_blockchain.get_schemas_by_type(schema_type)
        
        if not schemas:
            return jsonify({
                'success': False,
                'error': f'No schemas found for type: {schema_type}'
            }), 404
        
        formatted_schemas = []
        for s in schemas:
            formatted_schemas.append({
                'schema_id': s['schema_id'],
                'schema_name': s['schema_name'],
                'schema_type': s['schema_type'],
                'required_fields': s['required_fields'],
                'description': s['description'],
                'version': s['version']
            })
        
        return jsonify({
            'success': True,
            'schema_type': schema_type,
            'schemas': formatted_schemas
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/government/schemas/get_fields/<schema_type>')
@login_required
@government_required
def gov_get_schema_fields(schema_type):
    """Get existing fields for a schema type to pre-populate the form"""
    schemas = schema_blockchain.get_schemas_by_type(schema_type)
    
    # if schemas:
    #     # Return fields from the latest active schema of this type
    #     latest_schema = schemas[-1]
    #     return jsonify({
    #         'success': True,
    #         'schema_name': latest_schema.get('schema_name', ''),
    #         'description': latest_schema.get('description', ''),
    #         'fields': latest_schema.get('required_fields', [])
    #     })
    # else:
    #     # Return default fields based on type
    #     default_fields = get_default_fields_for_type(schema_type)
    #     return jsonify({
    #         'success': True,
    #         'schema_name': '',
    #         'description': '',
    #         'fields': default_fields
    #     })
    default_fields = get_default_fields_for_type(schema_type)
    return jsonify({'success': True,'schema_name': '','description': '','fields': default_fields
        })


def get_default_fields_for_type(schema_type):
    """Get default fields for each schema type"""
    defaults = {
        'vaccination': [
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": False, "description": "Full name of the patient"},
            {"field_name": "vaccine_name", "field_type": "string", "required": False, "description": "Name of the vaccine"},
            {"field_name": "dose_number", "field_type": "string", "required": True, "description": "Dose number (1st, 2nd, Booster)"},
            {"field_name": "batch_number", "field_type": "string", "required": False, "description": "Vaccine batch number"},
            {"field_name": "vaccination_date", "field_type": "timestamp", "required": False, "description": "Date of vaccination"},
            {"field_name": "next_due_date", "field_type": "string", "required": False, "description": "Next dose due date"},
            {"field_name": "administered_by", "field_type": "string", "required": False, "description": "Name of healthcare provider"},
            {"field_name": "vaccination_center", "field_type": "string", "required": False, "description": "Vaccination center name"}
        ],
        'test_result': [
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": False, "description": "Full name of the patient"},
            {"field_name": "test_name", "field_type": "string", "required": True, "description": "Name of the test"},
            {"field_name": "test_result", "field_type": "string", "required": True, "description": "Test result value"},
            {"field_name": "normal_range", "field_type": "string", "required": True, "description": "Normal range for the test"},
            {"field_name": "test_date", "field_type": "timestamp", "required": True, "description": "Date of test"},
            {"field_name": "lab_name", "field_type": "string", "required": False, "description": "Laboratory name"},
            {"field_name": "remarks", "field_type": "string", "required": False, "description": "Additional remarks"}
        ],
        'medical_report': [
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": False, "description": "Full name of the patient"},
            {"field_name": "report_type", "field_type": "string", "required": True, "description": "Type of medical report"},
            {"field_name": "report_data", "field_type": "string", "required": True, "description": "Detailed report content"},
            {"field_name": "diagnosis", "field_type": "string", "required": True, "description": "Medical diagnosis"},
            {"field_name": "doctor_name", "field_type": "string", "required": True, "description": "Name of attending doctor"},
            {"field_name": "report_date", "field_type": "timestamp", "required": True, "description": "Date of report"},
            {"field_name": "hospital_name", "field_type": "string", "required": False, "description": "Hospital name"}
        ],
        'general': [
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": True, "description": "Full name of the patient"},
            {"field_name": "record_type", "field_type": "string", "required": True, "description": "Type of record"},
            {"field_name": "record_data", "field_type": "string", "required": True, "description": "Record details"},
            {"field_name": "record_date", "field_type": "timestamp", "required": True, "description": "Date of record"}
        ]
    }
    return defaults.get(schema_type, [])


def init_db():
    with app.app_context():
        # Get database path and reset if schema changed
        db_uri = app.config['SQLALCHEMY_DATABASE_URI']
        
        if db_uri.startswith('sqlite:///'):
            db_path = db_uri.replace('sqlite:///', '')
            if not os.path.isabs(db_path):
                db_path = os.path.join(app.instance_path, db_path.replace('/', os.sep))
        else:
            db_path = 'instance/hospital.db'
        
        os.makedirs(app.instance_path, exist_ok=True)
        
        # Create all tables
        db.create_all()
        print("Database tables created/verified.")
        
        # Create admin user if not exists
        admin = User.query.filter_by(username='admin').first()
        if not admin:
            admin = User(
                username='admin',
                email='admin@hospital.com',
                full_name='System Administrator',
                department='IT',
                employee_id='ADMIN001',
                user_type='admin',
                is_approved=True
            )
            admin.set_password('admin123')
            db.session.add(admin)
            print("Admin user created: username='admin', password='admin123'")
        
        # Create government user if not exists
        gov_user = User.query.filter_by(username='government').first()
        if not gov_user:
            gov_user = User(
                username='government',
                email='gov@health.gov',
                full_name='Government Health Authority',
                department='Government',
                employee_id='GOV001',
                user_type='government',
                is_approved=True
            )
            gov_user.set_password('gov123')
            db.session.add(gov_user)
            print("Government user created: username='government', password='gov123'")
        
        # Create verifier user if not exists
        verifier = User.query.filter_by(username='verifier').first()
        if not verifier:
            verifier = User(
                username='verifier',
                email='verifier@hospital.com',
                full_name='Health Passport Verifier',
                department='Security',
                employee_id='VER001',
                user_type='verifier',
                is_approved=True
            )
            verifier.set_password('verifier123')
            db.session.add(verifier)
            print("Verifier user created: username='verifier', password='verifier123'")
        
        # Create staff user if not exists
        staff = User.query.filter_by(username='staff').first()
        if not staff:
            staff = User(
                username='staff',
                email='staff@hospital.com',
                full_name='Hospital Staff',
                department='General',
                employee_id='STAFF001',
                user_type='staff',
                is_approved=True
            )
            staff.set_password('staff123')
            db.session.add(staff)
            print("Staff user created: username='staff', password='staff123'")
        
        db.session.commit()
        
        # Initialize schema blockchain
        initialize_default_schemas()
        print("Schema blockchain initialized!")

if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0',debug=True, port=5000)