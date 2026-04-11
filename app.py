import os
import json
import sqlite3
import uuid
from datetime import datetime, date

import cloudinary
import cloudinary.uploader
import cloudinary.api
from flask import (Flask, render_template, request, redirect, url_for,
                   jsonify, flash)
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'metallurgy-study-dev-key')
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB
ALLOWED_EXTENSIONS = {'txt', 'pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx', 'md'}

os.makedirs('data', exist_ok=True)

# ---------------------------------------------------------------------------
# Cloudinary config
# ---------------------------------------------------------------------------
cloudinary.config(
    cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME'),
    api_key=os.environ.get('CLOUDINARY_API_KEY'),
    api_secret=os.environ.get('CLOUDINARY_API_SECRET'),
    secure=True,
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    db = sqlite3.connect('data/metallurgy.db')
    db.row_factory = sqlite3.Row
    return db


def init_db():
    db = get_db()
    db.execute('''
        CREATE TABLE IF NOT EXISTS notes (
            id           TEXT PRIMARY KEY,
            filename     TEXT NOT NULL,
            original_name TEXT NOT NULL,
            upload_date  TEXT NOT NULL,
            topic        TEXT,
            year         INTEGER,
            description  TEXT
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS quiz_history (
            id        TEXT PRIMARY KEY,
            date      TEXT NOT NULL,
            topic     TEXT,
            year      TEXT,
            questions TEXT NOT NULL,
            score     INTEGER,
            total     INTEGER
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS daily_quiz (
            id        TEXT PRIMARY KEY,
            date      TEXT NOT NULL,
            questions TEXT NOT NULL
        )
    ''')
    db.commit()
    db.close()


init_db()


def allowed_file(filename):
    return ('.' in filename and
            filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS)


def load_curriculum():
    with open('data/curriculum.json', 'r', encoding='utf-8') as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route('/')
def index():
    curriculum = load_curriculum()
    today = date.today().isoformat()
    db = get_db()
    daily_quiz_row = db.execute(
        'SELECT * FROM daily_quiz WHERE date = ?', (today,)
    ).fetchone()
    recent_notes = db.execute(
        'SELECT * FROM notes ORDER BY upload_date DESC LIMIT 5'
    ).fetchall()
    stats = db.execute(
        'SELECT COUNT(*) as count, AVG(CAST(score AS REAL)/total*100) as avg_pct '
        'FROM quiz_history WHERE score IS NOT NULL'
    ).fetchone()
    db.close()

    quiz_preview = None
    if daily_quiz_row:
        questions = json.loads(daily_quiz_row['questions'])
        quiz_preview = questions[:2]

    return render_template(
        'index.html',
        curriculum=curriculum,
        quiz_preview=quiz_preview,
        today=today,
        recent_notes=recent_notes,
        stats=stats,
    )


@app.route('/study')
@app.route('/study/<int:year>')
def study_guide(year=1):
    if year < 1 or year > 4:
        year = 1
    curriculum = load_curriculum()
    return render_template('study_guide.html', curriculum=curriculum, active_year=year)


@app.route('/quiz')
@app.route('/quiz/<int:year>')
def quiz(year=None):
    curriculum = load_curriculum()
    db = get_db()
    history = db.execute(
        'SELECT * FROM quiz_history WHERE score IS NOT NULL '
        'ORDER BY date DESC LIMIT 10'
    ).fetchall()
    db.close()
    return render_template('quiz.html', curriculum=curriculum,
                           selected_year=year, history=history)


# ---------------------------------------------------------------------------
# Quiz API
# ---------------------------------------------------------------------------

@app.route('/api/generate-quiz', methods=['POST'])
def generate_quiz():
    import anthropic

    data = request.get_json()
    year = data.get('year', 1)
    topic = data.get('topic', 'general metallurgy and chemical engineering')
    num_questions = int(data.get('num_questions', 5))
    today = date.today().isoformat()
    is_daily = data.get('daily', False)

    db = get_db()

    # Return cached daily quiz if available
    if is_daily:
        existing = db.execute(
            'SELECT * FROM daily_quiz WHERE date = ?', (today,)
        ).fetchone()
        if existing:
            db.close()
            return jsonify({
                'questions': json.loads(existing['questions']),
                'cached': True,
            })

    curriculum = load_curriculum()
    year_key = str(year) if str(year) in curriculum['years'] else '1'
    year_data = curriculum['years'][year_key]
    topics_list = [t['title'] for t in year_data['topics']]

    prompt = f"""You are a university metallurgy and chemical engineering professor.
Generate exactly {num_questions} multiple-choice quiz questions about {topic}
at Year {year} university level.

Year {year} topics: {', '.join(topics_list)}

Return ONLY a valid JSON array — no markdown fences, no extra text.
Use this exact structure:
[
  {{
    "question": "Question text",
    "options": ["A) ...", "B) ...", "C) ...", "D) ..."],
    "correct": 0,
    "explanation": "Why this answer is correct",
    "difficulty": "easy",
    "topic": "specific topic"
  }}
]

Rules:
- correct is the 0-based index of the correct option (0, 1, 2, or 3)
- Mix easy, medium, and hard questions
- Be specific to metallurgy and chemical engineering
- Include practical real-world context where possible
"""

    api_key = os.environ.get('ANTHROPIC_API_KEY')
    if not api_key:
        db.close()
        return jsonify({'error': 'ANTHROPIC_API_KEY not set in .env file'}), 500

    try:
        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model='claude-haiku-4-5-20251001',
            max_tokens=2048,
            messages=[{'role': 'user', 'content': prompt}],
        )

        response_text = message.content[0].text.strip()
        # Strip any accidental code fences
        if '```' in response_text:
            response_text = response_text.split('```')[1]
            if response_text.startswith('json'):
                response_text = response_text[4:]
            response_text = response_text.split('```')[0].strip()

        questions = json.loads(response_text)

        quiz_id = str(uuid.uuid4())

        if is_daily:
            db.execute(
                'INSERT OR REPLACE INTO daily_quiz (id, date, questions) VALUES (?, ?, ?)',
                (str(uuid.uuid4()), today, json.dumps(questions)),
            )

        db.execute(
            'INSERT INTO quiz_history (id, date, topic, year, questions, score, total) '
            'VALUES (?, ?, ?, ?, ?, NULL, ?)',
            (quiz_id, today, topic, str(year), json.dumps(questions), len(questions)),
        )
        db.commit()
        db.close()

        return jsonify({'questions': questions, 'quiz_id': quiz_id})

    except json.JSONDecodeError as e:
        db.close()
        return jsonify({'error': f'Failed to parse quiz response: {e}'}), 500
    except Exception as e:
        db.close()
        return jsonify({'error': str(e)}), 500


@app.route('/api/submit-quiz', methods=['POST'])
def submit_quiz():
    data = request.get_json()
    quiz_id = data.get('quiz_id')
    answers = data.get('answers', [])
    questions = data.get('questions', [])

    score = 0
    results = []
    for i, answer in enumerate(answers):
        if i < len(questions):
            correct = questions[i].get('correct', 0)
            is_correct = (answer == correct)
            if is_correct:
                score += 1
            results.append({
                'question': questions[i]['question'],
                'your_answer': answer,
                'correct_answer': correct,
                'options': questions[i].get('options', []),
                'is_correct': is_correct,
                'explanation': questions[i].get('explanation', ''),
                'topic': questions[i].get('topic', ''),
            })

    if quiz_id:
        db = get_db()
        db.execute(
            'UPDATE quiz_history SET score = ?, total = ? WHERE id = ?',
            (score, len(answers), quiz_id),
        )
        db.commit()
        db.close()

    percentage = round(score / len(answers) * 100) if answers else 0
    return jsonify({
        'score': score,
        'total': len(answers),
        'percentage': percentage,
        'grade': grade_label(percentage),
        'results': results,
    })


def grade_label(pct):
    if pct >= 85:
        return ('Distinction', 'success')
    elif pct >= 70:
        return ('Merit', 'info')
    elif pct >= 50:
        return ('Pass', 'warning')
    else:
        return ('Needs more study', 'danger')


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

@app.route('/notes')
def notes():
    db = get_db()
    all_notes = db.execute(
        'SELECT * FROM notes ORDER BY upload_date DESC'
    ).fetchall()
    db.close()
    curriculum = load_curriculum()
    return render_template('notes.html', notes=all_notes, curriculum=curriculum)


@app.route('/study-notes')
@app.route('/study-notes/<int:year>')
def study_notes(year=1):
    if year < 1 or year > 4:
        year = 1
    db = get_db()
    all_notes = db.execute(
        'SELECT * FROM notes ORDER BY upload_date DESC'
    ).fetchall()
    db.close()
    # Group notes by year
    notes_by_year = {1: [], 2: [], 3: [], 4: []}
    for note in all_notes:
        y = int(note['year']) if note['year'] else 1
        if y in notes_by_year:
            notes_by_year[y].append(note)
    curriculum = load_curriculum()
    return render_template('study_notes.html',
                           notes_by_year=notes_by_year,
                           active_year=year,
                           curriculum=curriculum)


@app.route('/notes/upload', methods=['POST'])
def upload_notes():
    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('notes'))

    file = request.files['file']
    if file.filename == '':
        flash('No file selected', 'error')
        return redirect(url_for('notes'))

    if file and allowed_file(file.filename):
        original_name = secure_filename(file.filename)
        public_id = f"metallurgy_notes/{uuid.uuid4()}_{original_name}"

        # Upload to Cloudinary as a raw file
        result = cloudinary.uploader.upload(
            file,
            public_id=public_id,
            resource_type='raw',
            use_filename=False,
        )
        cloudinary_url = result['secure_url']
        cloudinary_public_id = result['public_id']

        db = get_db()
        db.execute(
            'INSERT INTO notes (id, filename, original_name, upload_date, topic, year, description) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (
                str(uuid.uuid4()),
                cloudinary_public_id,   # store public_id as filename
                original_name,
                datetime.now().strftime('%Y-%m-%d %H:%M'),
                request.form.get('topic', ''),
                request.form.get('year', 1),
                request.form.get('description', ''),
            ),
        )
        db.commit()
        db.close()
        flash('Notes uploaded successfully!', 'success')
    else:
        flash('File type not allowed. Accepted: txt, pdf, png, jpg, doc, docx, md', 'error')

    return redirect(url_for('notes'))


@app.route('/notes/view/<note_id>')
def view_note(note_id):
    db = get_db()
    note = db.execute('SELECT * FROM notes WHERE id = ?', (note_id,)).fetchone()
    db.close()
    if not note:
        return jsonify({'error': 'File not found'}), 404

    # Fetch raw content from Cloudinary
    import urllib.request
    url = cloudinary.utils.cloudinary_url(note['filename'], resource_type='raw')[0]
    try:
        with urllib.request.urlopen(url) as resp:
            content = resp.read().decode('utf-8')
        return jsonify({'content': content, 'name': note['original_name']})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/notes/download/<note_id>')
def download_note(note_id):
    db = get_db()
    note = db.execute('SELECT * FROM notes WHERE id = ?', (note_id,)).fetchone()
    db.close()
    if note:
        url = cloudinary.utils.cloudinary_url(note['filename'], resource_type='raw')[0]
        return redirect(url)
    return 'File not found', 404


@app.route('/notes/delete/<note_id>', methods=['POST'])
def delete_note(note_id):
    db = get_db()
    note = db.execute('SELECT * FROM notes WHERE id = ?', (note_id,)).fetchone()
    if note:
        try:
            cloudinary.uploader.destroy(note['filename'], resource_type='raw')
        except Exception:
            pass
        db.execute('DELETE FROM notes WHERE id = ?', (note_id,))
        db.commit()
        flash('Note deleted', 'success')
    db.close()
    return redirect(url_for('notes'))


# ---------------------------------------------------------------------------
# Diagrams
# ---------------------------------------------------------------------------

@app.route('/diagrams')
@app.route('/diagrams/<category>')
def diagrams(category='all'):
    return render_template('diagrams.html', active_category=category)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
