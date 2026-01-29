# app.py - Enhanced Flask Application with Admin Dashboard & Custom Pricing
from flask import Flask, render_template, request, jsonify, redirect, session, flash, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import requests
import hmac
import hashlib
import secrets
from datetime import datetime, timedelta
from functools import wraps
import librouteros
from librouteros.login import plain
import os
from sqlalchemy import func
from apscheduler.schedulers.background import BackgroundScheduler

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///hotspot.db'
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'your-secret-key-change-this')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# Flask-Login setup
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'admin_login'

# Configuration
PAYSTACK_SECRET_KEY = os.getenv('PAYSTACK_SECRET_KEY', 'sk_test_your_key')
PAYSTACK_PUBLIC_KEY = os.getenv('PAYSTACK_PUBLIC_KEY', 'pk_test_your_key')
MIKROTIK_HOST = os.getenv('MIKROTIK_HOST', '192.168.88.1')
MIKROTIK_USER = os.getenv('MIKROTIK_USER', 'admin')
MIKROTIK_PASSWORD = os.getenv('MIKROTIK_PASSWORD', 'your_password')

# ============================================================================
# DATABASE MODELS
# ============================================================================

class Admin(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default='admin')  # admin, super_admin
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Package(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    slug = db.Column(db.String(50), unique=True, nullable=False)
    price = db.Column(db.Float, nullable=False)  # in GHS
    duration_hours = db.Column(db.Integer, nullable=False)
    data_limit_mb = db.Column(db.Integer, nullable=True)  # Optional data cap
    speed_limit = db.Column(db.String(20), default='10M/10M')  # Download/Upload
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True)
    sort_order = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    mac_address = db.Column(db.String(17), unique=True, nullable=False)
    email = db.Column(db.String(120))
    phone = db.Column(db.String(20))
    username = db.Column(db.String(50), unique=True)
    password = db.Column(db.String(50))
    package_id = db.Column(db.Integer, db.ForeignKey('package.id'))
    package = db.relationship('Package', backref='users')
    expires_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    payment_reference = db.Column(db.String(100))
    amount = db.Column(db.Float)
    total_purchases = db.Column(db.Integer, default=1)
    status = db.Column(db.String(20), default='active')  # active, expired, banned

class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(100), unique=True)
    email = db.Column(db.String(120))
    phone = db.Column(db.String(20))
    amount = db.Column(db.Float)
    status = db.Column(db.String(20))  # pending, completed, failed
    package_id = db.Column(db.Integer, db.ForeignKey('package.id'))
    package = db.relationship('Package', backref='transactions')
    mac_address = db.Column(db.String(17))
    payment_method = db.Column(db.String(20))  # card, mobile_money, bank
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)

class SystemSettings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(50), unique=True, nullable=False)
    value = db.Column(db.Text)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

@login_manager.user_loader
def load_user(user_id):
    return Admin.query.get(int(user_id))

def admin_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if current_user.role not in ['admin', 'super_admin']:
            flash('Unauthorized access', 'danger')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

def connect_mikrotik():
    try:
        api = librouteros.connect(
            host=MIKROTIK_HOST,
            username=MIKROTIK_USER,
            password=MIKROTIK_PASSWORD,
            login_method=plain
        )
        return api
    except Exception as e:
        print(f"MikroTik connection error: {e}")
        return None

def revoke_access(mac_address: str) -> bool:
    """Remove a device's access on MikroTik by deleting ip-binding and hotspot user.
    Returns True if router operations succeeded (best-effort), False otherwise.
    """
    api = connect_mikrotik()
    if not api:
        print(f"❌ Cannot revoke access; MikroTik unreachable")
        return False
    try:
        # Remove ip-binding entries for MAC
        try:
            for binding in api('/ip/hotspot/ip-binding/print'):
                if binding.get('mac-address') == mac_address:
                    api('/ip/hotspot/ip-binding/remove', **{'.id': binding['.id']})
        except Exception as e:
            print(f"⚠️ Error removing ip-binding for {mac_address}: {e}")

        # Remove hotspot user(s) matching MAC
        try:
            for user in api('/ip/hotspot/user/print'):
                if user.get('mac-address') == mac_address:
                    api('/ip/hotspot/user/remove', **{'.id': user['.id']})
        except Exception as e:
            print(f"⚠️ Error removing hotspot user for {mac_address}: {e}")

        print(f"✅ Revoked router access for {mac_address}")
        return True
    except Exception as e:
        print(f"❌ revoke_access general error: {e}")
        return False
    finally:
        try:
            api.close()
        except Exception:
            pass

def create_hotspot_user(username, password, mac_address, package):
    try:
        print(f"🔌 Connecting to MikroTik at {MIKROTIK_HOST}")
        api = connect_mikrotik()
        if not api:
            print(f"❌ Failed to connect to MikroTik")
            return False
        
        uptime_limit = f"{package.duration_hours}h"
        
        params = {
            'name': username,
            'password': password,
            'mac-address': mac_address,
            'limit-uptime': uptime_limit,
            'comment': f'Auto-created {datetime.now()}'
        }
        
        # Add speed limit if specified
        if package.speed_limit:
            params['rate-limit'] = package.speed_limit
        
        print(f"🔧 Creating hotspot user with params: {params}")
        api('/ip/hotspot/user/add', **params)
        api.close()
        print(f"✅ Hotspot user created successfully")
        return True
    except Exception as e:
        print(f"❌ Error creating hotspot user: {e}")
        return False

def get_dashboard_stats():
    """Get statistics for admin dashboard"""
    now = datetime.utcnow()
    today_start = datetime(now.year, now.month, now.day)
    week_start = now - timedelta(days=7)
    month_start = datetime(now.year, now.month, 1)
    
    stats = {
        'total_users': User.query.count(),
        'active_users': User.query.filter(User.expires_at > now).count(),
        'total_revenue': db.session.query(func.sum(Transaction.amount)).filter_by(status='completed').scalar() or 0,
        'today_revenue': db.session.query(func.sum(Transaction.amount)).filter(
            Transaction.status == 'completed',
            Transaction.completed_at >= today_start
        ).scalar() or 0,
        'week_revenue': db.session.query(func.sum(Transaction.amount)).filter(
            Transaction.status == 'completed',
            Transaction.completed_at >= week_start
        ).scalar() or 0,
        'month_revenue': db.session.query(func.sum(Transaction.amount)).filter(
            Transaction.status == 'completed',
            Transaction.completed_at >= month_start
        ).scalar() or 0,
        'today_sales': Transaction.query.filter(
            Transaction.status == 'completed',
            Transaction.completed_at >= today_start
        ).count(),
        'pending_transactions': Transaction.query.filter_by(status='pending').count(),
    }
    
    return stats

def clean_expired_sessions():
    """Background job: expire users whose time has elapsed and revoke router access."""
    try:
        with app.app_context():
            now = datetime.utcnow()
            expired_users = User.query.filter(
                User.expires_at != None,  # noqa: E711
                User.expires_at <= now,
                User.status == 'active'
            ).all()
            for u in expired_users:
                ok = revoke_access(u.mac_address)
                u.status = 'expired'
                db.session.commit()
                print(f"🧹 Expired {u.mac_address} ({u.username}), router_ok={ok}")
    except Exception as e:
        print(f"❌ clean_expired_sessions error: {e}")

def start_scheduler():
    """Start background scheduler for session expiry if enabled."""
    try:
        enabled = os.getenv('ENABLE_SCHEDULER', '1') == '1'
        if not enabled:
            print("⏸️ Scheduler disabled via ENABLE_SCHEDULER=0")
            return None
        scheduler = BackgroundScheduler(timezone='UTC')
        scheduler.add_job(clean_expired_sessions, 'interval', minutes=5, id='expire_sessions')
        scheduler.start()
        print("⏰ Background scheduler started (expire_sessions every 5 minutes)")
        return scheduler
    except Exception as e:
        print(f"❌ Failed to start scheduler: {e}")
        return None

# ============================================================================
# PUBLIC ROUTES (Customer-facing)
# ============================================================================

@app.route('/')
def index():
    mac_address = request.args.get('mac', 'unknown')
    ip_address = request.args.get('ip', request.remote_addr)
    
    print(f"🏠 Index route called - MAC: {mac_address}, IP: {ip_address}")
    
    # Check if user already has active session
    user = User.query.filter_by(mac_address=mac_address).first()
    if user and user.expires_at and user.expires_at > datetime.utcnow():
        print(f"👤 User has active session: {user.username}")
        return render_template('active.html', user=user)
    
    # Get active packages
    packages = Package.query.filter_by(is_active=True).order_by(Package.sort_order).all()
    print(f"📦 Found {len(packages)} active packages")
    
    return render_template('index_minimal.html', 
                         packages=packages,
                         mac=mac_address,
                         paystack_key=PAYSTACK_PUBLIC_KEY)

@app.route('/test')
def test():
    mac_address = request.args.get('mac', 'unknown')
    packages = Package.query.filter_by(is_active=True).order_by(Package.sort_order).all()
    
    print(f"🧪 Test route called - MAC: {mac_address}, Packages: {len(packages)}")
    
    return render_template('test.html', 
                         packages=packages,
                         mac=mac_address,
                         paystack_key=PAYSTACK_PUBLIC_KEY)

@app.route('/hello')
def hello():
    mac_address = request.args.get('mac', 'unknown')
    packages = Package.query.filter_by(is_active=True).order_by(Package.sort_order).all()
    
    print(f"👋 Hello route called - MAC: {mac_address}, Packages: {len(packages)}")
    
    return render_template('hello.html', 
                         packages=packages,
                         mac=mac_address,
                         paystack_key=PAYSTACK_PUBLIC_KEY)

@app.route('/raw')
def raw():
    packages = Package.query.filter_by(is_active=True).order_by(Package.sort_order).all()
    print(f"🔧 Raw route called - Packages: {len(packages)}")
    
    html = f"""
    <html>
    <head><title>Raw Test</title></head>
    <body>
        <h1>Raw HTML Test</h1>
        <p>If you can see this, Flask is working!</p>
        <p>Packages found: {len(packages)}</p>
        <ul>
    """
    
    for pkg in packages:
        html += f"<li>{pkg.name} - GH₵{pkg.price}</li>"
    
    html += """
        </ul>
        <p><a href="/">Go to main page</a></p>
        <p><a href="/clear-session">Clear active session</a></p>
    </body>
    </html>
    """
    
    return html

@app.route('/clear-session')
def clear_session():
    mac_address = request.args.get('mac', 'unknown')
    print(f"🧹 Clearing session for MAC: {mac_address}")
    
    # Clear the user's session by setting expires_at to past
    user = User.query.filter_by(mac_address=mac_address).first()
    if user:
        user.expires_at = datetime.utcnow() - timedelta(hours=1)
        db.session.commit()
        print(f"✅ Session cleared for user: {user.username}")
    
    return redirect('/')

@app.route('/initiate-payment', methods=['POST'])
def initiate_payment():
    data = request.json
    email = data.get('email')
    phone = data.get('phone', '')
    package_id = data.get('package_id')
    mac_address = data.get('mac_address')
    
    print(f"💳 Initiating payment for package {package_id}, email: {email}, mac: {mac_address}")
    
    package = Package.query.get(package_id)
    if not package or not package.is_active:
        print(f"❌ Invalid package: {package_id}")
        return jsonify({'error': 'Invalid package'}), 400
    
    amount = int(package.price * 100)  # Convert to pesewas
    reference = f"HS-{secrets.token_hex(8)}"
    
    print(f"💰 Amount: {package.price} GHS ({amount} pesewas), Reference: {reference}")
    
    # Save transaction
    transaction = Transaction(
        reference=reference,
        email=email,
        phone=phone,
        amount=package.price,
        status='pending',
        package_id=package.id,
        mac_address=mac_address
    )
    db.session.add(transaction)
    db.session.commit()
    
    print(f"📝 Transaction saved to database: {transaction.id}")
    
    # Initialize Paystack payment
    headers = {
        'Authorization': f'Bearer {PAYSTACK_SECRET_KEY}',
        'Content-Type': 'application/json'
    }
    
    payload = {
        'email': email,
        'amount': amount,
        'currency': 'GHS',  # Specify Ghanaian Cedi currency
        'reference': reference,
        'callback_url': request.url_root + 'verify-payment',
        'metadata': {
            'package_id': package.id,
            'package_name': package.name,
            'mac_address': mac_address,
            'phone': phone
        }
    }
    
    print(f"🌐 Sending request to Paystack with payload: {payload}")
    
    response = requests.post(
        'https://api.paystack.co/transaction/initialize',
        json=payload,
        headers=headers
    )
    
    print(f"📡 Paystack response: {response.status_code} - {response.text}")
    
    if response.status_code == 200:
        return jsonify(response.json())
    else:
        return jsonify({'error': 'Payment initialization failed'}), 500

@app.route('/webhook', methods=['POST'])
def webhook():
    signature = request.headers.get('X-Paystack-Signature')
    body = request.get_data(as_text=True)
    
    computed_signature = hmac.new(
        PAYSTACK_SECRET_KEY.encode('utf-8'),
        body.encode('utf-8'),
        hashlib.sha512
    ).hexdigest()
    
    if signature != computed_signature:
        return jsonify({'error': 'Invalid signature'}), 401
    
    event = request.json
    
    if event['event'] == 'charge.success':
        data = event['data']
        reference = data['reference']
        
        transaction = Transaction.query.filter_by(reference=reference).first()
        if transaction and transaction.status != 'completed':
            # Validate amount and currency
            try:
                paid_amount = int(data.get('amount', 0))
                paid_currency = data.get('currency', '').upper()
                expected_amount = int((transaction.amount or 0) * 100)
                if paid_amount != expected_amount or paid_currency != 'GHS':
                    print(f"❌ Amount/Currency mismatch for {reference}: paid={paid_amount} {paid_currency}, expected={expected_amount} GHS")
                    return jsonify({'error': 'Amount or currency mismatch'}), 400
            except Exception as e:
                print(f"❌ Verification extraction error: {e}")
                return jsonify({'error': 'Verification error'}), 400
            transaction.status = 'completed'
            transaction.completed_at = datetime.utcnow()
            transaction.payment_method = data.get('channel', 'unknown')
            
            # Create hotspot user
            username = f"user_{secrets.token_hex(4)}"
            password = secrets.token_hex(6)
            package = transaction.package
            
            mikrotik_success = create_hotspot_user(username, password, transaction.mac_address, package)
            
            if mikrotik_success:
                print(f"✅ Hotspot user created successfully on MikroTik")
            else:
                print(f"⚠️ MikroTik unavailable - creating user in database only (for testing)")
            
            # Check if user exists
            user = User.query.filter_by(mac_address=transaction.mac_address).first()
            
            if user:
                # Existing user - extend time
                user.total_purchases += 1
                if user.expires_at and user.expires_at > datetime.utcnow():
                    user.expires_at += timedelta(hours=package.duration_hours)
                else:
                    user.expires_at = datetime.utcnow() + timedelta(hours=package.duration_hours)
            else:
                # New user
                user = User(
                    mac_address=transaction.mac_address,
                    email=transaction.email,
                    phone=transaction.phone,
                    username=username,
                    password=password,
                    package_id=package.id,
                    expires_at=datetime.utcnow() + timedelta(hours=package.duration_hours),
                    payment_reference=reference,
                    amount=transaction.amount
                )
                db.session.add(user)
            
            db.session.commit()
    
    return jsonify({'status': 'success'}), 200

@app.route('/verify-payment')
def verify_payment():
    reference = request.args.get('reference')
    
    if not reference:
        return render_template('error.html', message='No payment reference provided')
    
    print(f"🔍 Verifying payment with reference: {reference}")
    
    # First check if user already exists (from webhook)
    user = User.query.filter_by(payment_reference=reference).first()
    if user:
        print(f"✅ User found from webhook: {user.username}")
        return render_template('success.html', user=user)
    
    # If user doesn't exist, verify with Paystack and create user
    headers = {
        'Authorization': f'Bearer {PAYSTACK_SECRET_KEY}'
    }
    
    print(f"🌐 Verifying with Paystack API...")
    response = requests.get(
        f'https://api.paystack.co/transaction/verify/{reference}',
        headers=headers
    )
    
    print(f"📡 Paystack response status: {response.status_code}")
    
    if response.status_code == 200:
        data = response.json()['data']
        print(f"📊 Paystack data: {data}")
        
        if data['status'] == 'success':
            print(f"✅ Payment verified as successful")
            # Get transaction from database
            transaction = Transaction.query.filter_by(reference=reference).first()
            if transaction:
                print(f"📝 Transaction found: {transaction.id}")
                # Validate amount and currency
                try:
                    paid_amount = int(data.get('amount', 0))
                    paid_currency = data.get('currency', '').upper()
                    expected_amount = int((transaction.amount or 0) * 100)
                    if paid_amount != expected_amount or paid_currency != 'GHS':
                        print(f"❌ Amount/Currency mismatch for {reference}: paid={paid_amount} {paid_currency}, expected={expected_amount} GHS")
                        return render_template('error.html', message='Amount or currency mismatch')
                except Exception as e:
                    print(f"❌ Verification extraction error: {e}")
                    return render_template('error.html', message='Verification error')
                # Create hotspot user
                username = f"user_{secrets.token_hex(4)}"
                password = secrets.token_hex(6)
                package = transaction.package
                
                print(f"🔧 Creating hotspot user: {username}")
                mikrotik_success = create_hotspot_user(username, password, transaction.mac_address, package)
                
                if mikrotik_success:
                    print(f"✅ Hotspot user created successfully on MikroTik")
                else:
                    print(f"⚠️ MikroTik unavailable - creating user in database only (for testing)")
                
                # Check if user exists
                user = User.query.filter_by(mac_address=transaction.mac_address).first()
                
                if user:
                    print(f"👤 Existing user found, extending time")
                    # Existing user - extend time
                    user.total_purchases += 1
                    if user.expires_at and user.expires_at > datetime.utcnow():
                        user.expires_at += timedelta(hours=package.duration_hours)
                    else:
                        user.expires_at = datetime.utcnow() + timedelta(hours=package.duration_hours)
                else:
                    print(f"👤 Creating new user")
                    # New user
                    user = User(
                        mac_address=transaction.mac_address,
                        email=transaction.email,
                        phone=transaction.phone,
                        username=username,
                        password=password,
                        package_id=package.id,
                        expires_at=datetime.utcnow() + timedelta(hours=package.duration_hours),
                        payment_reference=reference,
                        amount=transaction.amount
                    )
                    db.session.add(user)
                
                # Update transaction status
                transaction.status = 'completed'
                transaction.completed_at = datetime.utcnow()
                transaction.payment_method = data.get('channel', 'unknown')
                
                db.session.commit()
                print(f"✅ User created and transaction updated successfully")
                return render_template('success.html', user=user)
            else:
                print(f"❌ Transaction not found in database")
        else:
            print(f"❌ Payment status not successful: {data['status']}")
    else:
        print(f"❌ Paystack API error: {response.status_code} - {response.text}")
    
    return render_template('error.html', message='Payment verification failed')

# ============================================================================
# ADMIN ROUTES
# ============================================================================

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if current_user.is_authenticated:
        return redirect(url_for('admin_dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        admin = Admin.query.filter_by(username=username).first()
        
        if admin and admin.check_password(password):
            login_user(admin)
            flash('Login successful!', 'success')
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Invalid username or password', 'danger')
    
    return render_template('admin/login.html')

@app.route('/admin/logout')
@login_required
def admin_logout():
    logout_user()
    flash('Logged out successfully', 'success')
    return redirect(url_for('admin_login'))

@app.route('/admin')
@admin_required
def admin_dashboard():
    stats = get_dashboard_stats()
    
    # Recent transactions
    recent_transactions = Transaction.query.order_by(
        Transaction.created_at.desc()
    ).limit(10).all()
    
    # Package performance
    package_stats = db.session.query(
        Package.name,
        func.count(Transaction.id).label('sales'),
        func.sum(Transaction.amount).label('revenue')
    ).join(Transaction).filter(
        Transaction.status == 'completed'
    ).group_by(Package.id).all()
    
    # Active users
    active_users = User.query.filter(
        User.expires_at > datetime.utcnow()
    ).order_by(User.expires_at.desc()).limit(10).all()
    
    return render_template('admin/dashboard.html',
                         stats=stats,
                         recent_transactions=recent_transactions,
                         package_stats=package_stats,
                         active_users=active_users)

@app.route('/admin/packages')
@admin_required
def admin_packages():
    packages = Package.query.order_by(Package.sort_order).all()
    return render_template('admin/packages.html', packages=packages)

@app.route('/admin/packages/create', methods=['GET', 'POST'])
@admin_required
def create_package():
    if request.method == 'POST':
        package = Package(
            name=request.form.get('name'),
            slug=request.form.get('slug'),
            price=float(request.form.get('price')),
            duration_hours=int(request.form.get('duration_hours')),
            data_limit_mb=int(request.form.get('data_limit_mb')) if request.form.get('data_limit_mb') else None,
            speed_limit=request.form.get('speed_limit'),
            description=request.form.get('description'),
            sort_order=int(request.form.get('sort_order', 0)),
            is_active=bool(request.form.get('is_active'))
        )
        
        db.session.add(package)
        db.session.commit()
        
        flash(f'Package "{package.name}" created successfully!', 'success')
        return redirect(url_for('admin_packages'))
    
    return render_template('admin/package_form.html', package=None)

@app.route('/admin/packages/<int:id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_package(id):
    package = Package.query.get_or_404(id)
    
    if request.method == 'POST':
        package.name = request.form.get('name')
        package.slug = request.form.get('slug')
        package.price = float(request.form.get('price'))
        package.duration_hours = int(request.form.get('duration_hours'))
        package.data_limit_mb = int(request.form.get('data_limit_mb')) if request.form.get('data_limit_mb') else None
        package.speed_limit = request.form.get('speed_limit')
        package.description = request.form.get('description')
        package.sort_order = int(request.form.get('sort_order', 0))
        package.is_active = bool(request.form.get('is_active'))
        
        db.session.commit()
        
        flash(f'Package "{package.name}" updated successfully!', 'success')
        return redirect(url_for('admin_packages'))
    
    return render_template('admin/package_form.html', package=package)

@app.route('/admin/packages/<int:id>/delete', methods=['POST'])
@admin_required
def delete_package(id):
    package = Package.query.get_or_404(id)
    db.session.delete(package)
    db.session.commit()
    
    flash(f'Package "{package.name}" deleted successfully!', 'success')
    return redirect(url_for('admin_packages'))

@app.route('/admin/users')
@admin_required
def admin_users():
    page = request.args.get('page', 1, type=int)
    per_page = 20
    
    users = User.query.order_by(User.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
    
    return render_template('admin/users.html', users=users)

@app.route('/admin/transactions')
@admin_required
def admin_transactions():
    page = request.args.get('page', 1, type=int)
    status = request.args.get('status', 'all')
    per_page = 20
    
    query = Transaction.query
    if status != 'all':
        query = query.filter_by(status=status)
    
    transactions = query.order_by(Transaction.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
    
    return render_template('admin/transactions.html', 
                         transactions=transactions,
                         current_status=status)

@app.route('/admin/reports')
@admin_required
def admin_reports():
    # Date filters
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date:
        start_date = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d')
    if not end_date:
        end_date = datetime.utcnow().strftime('%Y-%m-%d')
    
    # Convert to datetime
    start = datetime.strptime(start_date, '%Y-%m-%d')
    end = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
    
    # Revenue by day
    daily_revenue = db.session.query(
        func.date(Transaction.completed_at).label('date'),
        func.sum(Transaction.amount).label('revenue'),
        func.count(Transaction.id).label('count')
    ).filter(
        Transaction.status == 'completed',
        Transaction.completed_at >= start,
        Transaction.completed_at < end
    ).group_by(func.date(Transaction.completed_at)).all()
    
    # Revenue by package
    package_revenue = db.session.query(
        Package.name,
        func.sum(Transaction.amount).label('revenue'),
        func.count(Transaction.id).label('sales')
    ).join(Transaction).filter(
        Transaction.status == 'completed',
        Transaction.completed_at >= start,
        Transaction.completed_at < end
    ).group_by(Package.id).all()
    
    # Payment methods
    payment_methods = db.session.query(
        Transaction.payment_method,
        func.count(Transaction.id).label('count'),
        func.sum(Transaction.amount).label('revenue')
    ).filter(
        Transaction.status == 'completed',
        Transaction.completed_at >= start,
        Transaction.completed_at < end
    ).group_by(Transaction.payment_method).all()
    
    return render_template('admin/reports.html',
                         daily_revenue=daily_revenue,
                         package_revenue=package_revenue,
                         payment_methods=payment_methods,
                         start_date=start_date,
                         end_date=end_date)

@app.route('/admin/reports/export')
@admin_required
def export_reports():
    """Export reports as CSV"""
    import csv
    from io import StringIO
    from flask import make_response
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    start = datetime.strptime(start_date, '%Y-%m-%d')
    end = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
    
    transactions = Transaction.query.filter(
        Transaction.status == 'completed',
        Transaction.completed_at >= start,
        Transaction.completed_at < end
    ).all()
    
    si = StringIO()
    writer = csv.writer(si)
    writer.writerow(['Date', 'Reference', 'Email', 'Package', 'Amount', 'Payment Method'])
    
    for t in transactions:
        writer.writerow([
            t.completed_at.strftime('%Y-%m-%d %H:%M'),
            t.reference,
            t.email,
            t.package.name if t.package else 'N/A',
            f'GHS {t.amount:.2f}',
            t.payment_method or 'N/A'
        ])
    
    output = make_response(si.getvalue())
    output.headers["Content-Disposition"] = f"attachment; filename=transactions_{start_date}_to_{end_date}.csv"
    output.headers["Content-type"] = "text/csv"
    
    return output

# ============================================================================
# INITIALIZATION
# ============================================================================

def init_database():
    """Initialize database with default data"""
    with app.app_context():
        db.create_all()
        
        # Create default admin if none exists
        if Admin.query.count() == 0:
            admin = Admin(
                username='admin',
                email='admin@example.com',
                role='super_admin'
            )
            admin.set_password('admin123')  # CHANGE THIS!
            db.session.add(admin)
            print("✅ Default admin created - username: admin, password: admin123")
        
        # Create default packages if none exist
        if Package.query.count() == 0:
            packages = [
                Package(name='Bronze', slug='bronze', price=1, duration_hours=1, 
                       speed_limit='5M/5M', sort_order=1, 
                       description='Perfect for quick browsing'),
                Package(name='Silver', slug='silver', price=3, duration_hours=24, 
                       speed_limit='10M/10M', sort_order=2,
                       description='Best value for a full day'),
                Package(name='Gold', slug='gold', price=10, duration_hours=168, 
                       speed_limit='20M/20M', sort_order=3,
                       description='Premium speed for a whole week'),
            ]
            db.session.add_all(packages)
            print("✅ Default packages created")
        
        db.session.commit()
        print("✅ Database initialized successfully!")

if __name__ == '__main__':
    with app.app_context():
        init_database()
    # Start background expiry scheduler in development mode.
    # For production with multiple Gunicorn workers, run a single dedicated scheduler process or set ENABLE_SCHEDULER=0 here and run via cron.
    start_scheduler()
    app.run(host='0.0.0.0', port=5000, debug=True)