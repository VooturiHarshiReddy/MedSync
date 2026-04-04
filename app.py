import os
import uuid
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, flash
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import google.generativeai as genai
from PIL import Image
from models import db, User, Medicine, Reminder, AccessRequest, ActivityLog, HealthLog

app = Flask(__name__)
app.secret_key = "medsync_secret"
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///medsync.db'
app.config['UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads')
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

db.init_app(app)

with app.app_context():
    db.create_all()

def log_activity(user_id, action, performed_by):
    log = ActivityLog(user_id=user_id, action=action, performed_by=performed_by)
    db.session.add(log)
    db.session.commit()

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    elif 'caregiver_id' in session:
        return redirect(url_for('caregiver_dashboard'))
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = generate_password_hash(request.form['password'])
        secret_code = str(uuid.uuid4())[:8].upper()
        
        user = User(name=name, email=email, password=password, secret_code=secret_code)
        db.session.add(user)
        db.session.commit()
        flash("Registration successful. Please log in.")
        return redirect(url_for('login'))
    return render_template('login.html', show_register=True)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password, password):
            session['user_id'] = user.id
            return redirect(url_for('dashboard'))
        flash("Invalid email or password")
    return render_template('login.html', show_register=False)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session: return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if not user:
        session.clear()
        return redirect(url_for('login'))
    medicines = Medicine.query.filter_by(user_id=user.id).all()
    requests = AccessRequest.query.filter_by(patient_id=user.id, status='pending').all()
    health_logs = HealthLog.query.filter_by(user_id=user.id).order_by(HealthLog.timestamp.desc()).limit(5).all()
    activity_logs = ActivityLog.query.filter_by(user_id=user.id).order_by(ActivityLog.timestamp.desc()).limit(10).all()
    caregivers = AccessRequest.query.filter_by(patient_id=user.id, status='approved').all()
    return render_template('dashboard.html', user=user, medicines=medicines, requests=requests, health_logs=health_logs, logs=activity_logs, caregivers=caregivers)

@app.route('/save_api_key', methods=['POST'])
def save_api_key():
    if 'user_id' not in session: return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if not user:
        session.clear()
        return redirect(url_for('login'))
    user.gemini_api_key = request.form.get('api_key')
    db.session.commit()
    flash("API Key saved.")
    return redirect(url_for('dashboard'))

@app.route('/generate_secret', methods=['POST'])
def generate_secret():
    if 'user_id' not in session: return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if not user:
        session.clear()
        return redirect(url_for('login'))
    user.secret_code = str(uuid.uuid4())[:8].upper()
    # Cancel pending requests
    pending = AccessRequest.query.filter_by(patient_id=user.id, status='pending').all()
    for req in pending:
        db.session.delete(req)
    # Cancel approved so caregivers need to request again
    approved = AccessRequest.query.filter_by(patient_id=user.id, status='approved').all()
    for req in approved:
        db.session.delete(req)
        
    db.session.commit()
    log_activity(user.id, "Regenerated secret code. All caregivers logged out.", "self")
    flash("New secret code generated. All caregivers logged out.")
    return redirect(url_for('dashboard'))

@app.route('/add_medicine', methods=['POST'])
def add_medicine():
    if 'user_id' not in session and 'caregiver_id' not in session: return redirect(url_for('login'))
    
    user_id = session.get('user_id') or session.get('caregiver_id')
    perf_by = "self" if 'user_id' in session else session.get('caregiver_name')

    name = request.form['name']
    dosage = request.form['dosage']
    time = request.form['time']
    
    file = request.files.get('image')
    image_path = None
    if file and file.filename:
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        image_path = filename
        
        user = User.query.get(user_id)
        if user and user.gemini_api_key:
            try:
                genai.configure(api_key=user.gemini_api_key)
                model = genai.GenerativeModel('gemini-1.5-flash')
                img = Image.open(filepath)
                prompt = f"You are a medical assistant verifying images. Look at this image. Is it a medicine or a tablet? Does it look like or contain the name '{name}'? Reply with 'YES' if it matches the name or is a general valid medicine. Reply 'NO_MATCH' if it is definitely a random or invalid picture."
                response = model.generate_content([prompt, img])
                if 'NO_MATCH' in response.text.upper():
                    os.remove(filepath)
                    flash(f"Invalid tablet name and picture uploaded. AI could not verify this as '{name}'.")
                    return redirect(url_for('dashboard') if 'user_id' in session else url_for('caregiver_dashboard'))
                flash("AI Verified: valid medicine matched.")
            except Exception as e:
                flash(f"AI Verification error: {str(e)}")
        else:
            flash("Notice: AI Image Verification skipped. Add your Gemini API Key above to enable it.")

    med = Medicine(user_id=user_id, name=name, dosage=dosage, time=time, image_path=image_path)
    db.session.add(med)
    db.session.commit()
    log_activity(user_id, f"Added medicine: {name}", perf_by)
    flash("Medicine added!")
    return redirect(url_for('dashboard') if 'user_id' in session else url_for('caregiver_dashboard'))

@app.route('/delete_medicine/<int:med_id>')
def delete_medicine(med_id):
    if 'user_id' not in session and 'caregiver_id' not in session: return redirect(url_for('login'))
    user_id = session.get('user_id') or session.get('caregiver_id')
    perf_by = "self" if 'user_id' in session else session.get('caregiver_name')
    
    med = Medicine.query.get(med_id)
    if med and med.user_id == user_id:
        db.session.delete(med)
        db.session.commit()
        log_activity(user_id, f"Deleted medicine: {med.name}", perf_by)
        flash("Medicine deleted.")
    return redirect(url_for('dashboard') if 'user_id' in session else url_for('caregiver_dashboard'))

@app.route('/caregiver_access', methods=['GET', 'POST'])
def caregiver_access():
    if request.method == 'POST':
        action = request.form.get('action')
        secret_code = request.form.get('secret_code')
        name = request.form.get('name')
        
        user = User.query.filter_by(secret_code=secret_code).first()
        if not user:
            flash("Invalid secret code")
            return redirect(url_for('caregiver_access'))
            
        if action == "request":
            req = AccessRequest(patient_id=user.id, caregiver_name=name)
            db.session.add(req)
            db.session.commit()
            flash("Access request sent to patient.")
        elif action == "login":
            req = AccessRequest.query.filter_by(patient_id=user.id, caregiver_name=name, status='approved').first()
            if req:
                session['caregiver_name'] = name
                session['caregiver_id'] = user.id
                session['cg_secret'] = secret_code
                return redirect(url_for('caregiver_dashboard'))
            else:
                flash("Access not approved or not requested.")
    return render_template('caregiver_login.html')

@app.route('/caregiver_dashboard')
def caregiver_dashboard():
    if 'caregiver_id' not in session: return redirect(url_for('caregiver_access'))
    user = User.query.get(session['caregiver_id'])
    if not user or user.secret_code != session.get('cg_secret'):
        session.clear()
        flash("Patient regenerated code. You have been logged out.")
        return redirect(url_for('caregiver_access'))
        
    medicines = Medicine.query.filter_by(user_id=user.id).all()
    health_logs = HealthLog.query.filter_by(user_id=user.id).order_by(HealthLog.timestamp.desc()).limit(10).all()
    return render_template('caregiver_dashboard.html', user=user, medicines=medicines, health_logs=health_logs)

@app.route('/approve/<int:req_id>')
def approve_request(req_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    req = AccessRequest.query.get(req_id)
    if req and req.patient_id == session['user_id']:
        req.status = 'approved'
        db.session.commit()
        log_activity(session['user_id'], f"Approved caregiver: {req.caregiver_name}", "self")
    return redirect(url_for('dashboard'))

@app.route('/reject/<int:req_id>')
def reject_request(req_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    req = AccessRequest.query.get(req_id)
    if req and req.patient_id == session['user_id']:
        req.status = 'rejected'
        db.session.delete(req) # Just delete if rejected
        db.session.commit()
    return redirect(url_for('dashboard'))

@app.route('/add_health_log', methods=['POST'])
def add_health_log():
    if 'user_id' not in session: return redirect(url_for('login'))
    symptom = request.form.get('symptom')
    value = request.form.get('value')
    date = datetime.utcnow().strftime("%Y-%m-%d")
    h = HealthLog(user_id=session['user_id'], symptom=symptom, value=value, date=date)
    db.session.add(h)
    db.session.commit()
    log_activity(session['user_id'], f"Logged health: {symptom}", "self")
    flash("Health log added")
    return redirect(url_for('dashboard'))

@app.route('/api/medicines_today')
def get_medicines_today():
    user_id = session.get('user_id') or session.get('caregiver_id')
    if not user_id: return jsonify([])
    
    meds = Medicine.query.filter_by(user_id=user_id).all()
    res = []
    for m in meds:
        res.append({
            'id': m.id,
            'name': m.name,
            'dosage': m.dosage,
            'time': m.time,
            'image': m.image_path
        })
    return jsonify(res)

@app.route('/diet_recommendation', methods=['POST'])
def diet_recommendation():
    disease = request.form.get('disease', '').lower()
    
    user_id = session.get('user_id')
    user = User.query.get(user_id) if user_id else None
    
    if user and user.gemini_api_key:
        try:
            genai.configure(api_key=user.gemini_api_key)
            model = genai.GenerativeModel('gemini-1.5-flash')
            prompt = f"Create a comprehensive real diet plan for someone suffering from {disease}. Format strictly by writing 'Recommendations:' followed by the detailed plan, and 'Avoid:' followed by the foods to avoid."
            resp = model.generate_content(prompt)
            text = resp.text
            rec = text
            avoid = "See recommendations above."
            if "Avoid:" in text:
                parts = text.split("Avoid:", 1)
                rec = parts[0].replace("Recommendations:", "").strip()
                avoid = parts[1].strip()
            return jsonify({'recommendation': rec, 'avoid': avoid})
        except Exception as e:
            return jsonify({'recommendation': f"AI Error: {str(e)}", 'avoid': "Please check your API Key."})

    return jsonify({'recommendation': "API KEY REQUIRED: Please add your Gemini API Key in the 'AI Setup' box to generate real diet plans.", 'avoid': "Cannot generate AI plan without API Key."})

if __name__ == '__main__':
    app.run(debug=True, port=8000)
