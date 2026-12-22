
from flask import (
    Flask, render_template, request,
    redirect, url_for, session, flash,
    send_file, make_response
)

import sqlite3
import os
import uuid
from io import BytesIO

from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from storage import upload_file, download_file, delete_file


# Flask configuration
app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY", "dev-only-change-this-key"
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "database.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_EXTENSIONS = {
    "pdf", "doc", "docx", "txt", "png", "jpg", "jpeg"
}


# Database connection
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


# Create database tables
def create_table():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fullname TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    conn.commit()
    conn.close()


# Check allowed file types
def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# Home page
@app.route("/")
def home():
    return render_template("index.html")


# Registration
@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        fullname = request.form.get("fullname", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not fullname or not email or not password:
            flash("Please fill in all fields.")
            return redirect(url_for("register"))

        hashed_password = generate_password_hash(password)
        conn = get_db()

        try:
            conn.execute(
                """
                INSERT INTO students (fullname, email, password)
                VALUES (?, ?, ?)
                """,
                (fullname, email, hashed_password)
            )

            conn.commit()
            flash("Registration successful! Please login.")

        except sqlite3.IntegrityError:
            flash("Email already registered.")

        finally:
            conn.close()

        return redirect(url_for("login"))

    return render_template("register.html")


# Login
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()

        student = conn.execute(
            "SELECT * FROM students WHERE email = ?",
            (email,)
        ).fetchone()

        conn.close()

        if student and check_password_hash(
            student["password"], password
        ):
            session.clear()
            session["student_id"] = student["id"]
            session["student_name"] = student["fullname"]

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.")

    return render_template("login.html")


# Dashboard with statistics, search and filters
@app.route("/dashboard")
def dashboard():

    if "student_id" not in session:
        return redirect(url_for("login"))

    search_query = request.args.get("search", "").strip()
    file_type = request.args.get("type", "all").lower()

    if file_type not in {"all", "pdf", "image", "other"}:
        file_type = "all"

    conn = get_db()

    documents = conn.execute(
        """
        SELECT * FROM documents
        WHERE student_id = ?
        ORDER BY id DESC
        """,
        (session["student_id"],)
    ).fetchall()

    conn.close()

    # Dashboard statistics
    total_documents = len(documents)

    pdf_count = sum(
        1 for doc in documents
        if doc["filename"].lower().endswith(".pdf")
    )

    image_count = sum(
        1 for doc in documents
        if doc["filename"].lower().endswith(
            (".png", ".jpg", ".jpeg")
        )
    )

    other_count = total_documents - pdf_count - image_count

    # Search documents
    filtered_documents = documents

    if search_query:
        filtered_documents = [
            doc for doc in filtered_documents
            if search_query.lower() in doc["filename"].lower()
        ]

    # Filter by document type
    if file_type == "pdf":
        filtered_documents = [
            doc for doc in filtered_documents
            if doc["filename"].lower().endswith(".pdf")
        ]

    elif file_type == "image":
        filtered_documents = [
            doc for doc in filtered_documents
            if doc["filename"].lower().endswith(
                (".png", ".jpg", ".jpeg")
            )
        ]

    elif file_type == "other":
        filtered_documents = [
            doc for doc in filtered_documents
            if not doc["filename"].lower().endswith(
                (".pdf", ".png", ".jpg", ".jpeg")
            )
        ]

    return render_template(
        "dashboard.html",
        documents=filtered_documents,
        total_documents=total_documents,
        pdf_count=pdf_count,
        image_count=image_count,
        other_count=other_count,
        search_query=search_query,
        file_type=file_type
    )


# Upload document
@app.route("/upload", methods=["POST"])
def upload():

    if "student_id" not in session:
        return redirect(url_for("login"))

    if "file" not in request.files:
        flash("Please select a file.")
        return redirect(url_for("dashboard"))

    file = request.files["file"]

    if file.filename == "":
        flash("No file selected.")
        return redirect(url_for("dashboard"))

    if not allowed_file(file.filename):
        flash("File type not allowed.")
        return redirect(url_for("dashboard"))

    original_filename = secure_filename(file.filename)
    stored_name = str(uuid.uuid4()) + "_" + original_filename

    conn = get_db()

    try:
        upload_file(file, stored_name)

        conn.execute(
            """
            INSERT INTO documents
            (student_id, filename, stored_name)
            VALUES (?, ?, ?)
            """,
            (
                session["student_id"],
                original_filename,
                stored_name
            )
        )

        conn.commit()
        flash("Document uploaded successfully!")

    except Exception as error:
        print("Upload error:", error)
        flash("Could not upload document.")

        try:
            delete_file(stored_name)
        except Exception:
            pass

    finally:
        conn.close()

    return redirect(url_for("dashboard"))


# Download document
@app.route("/download/<int:document_id>")
def download(document_id):

    if "student_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()

    document = conn.execute(
        """
        SELECT * FROM documents
        WHERE id = ? AND student_id = ?
        """,
        (document_id, session["student_id"])
    ).fetchone()

    conn.close()

    if document is None:
        return "Document not found.", 404

    try:
        file_data = download_file(document["stored_name"])
    except Exception as error:
        print("Download error:", error)
        return "File is missing.", 404

    return send_file(
        BytesIO(file_data),
        as_attachment=True,
        download_name=document["filename"]
    )


# Preview PDF and image documents
@app.route("/preview/<int:document_id>")
def preview(document_id):

    if "student_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()

    document = conn.execute(
        """
        SELECT * FROM documents
        WHERE id = ? AND student_id = ?
        """,
        (document_id, session["student_id"])
    ).fetchone()

    conn.close()

    if document is None:
        return "Document not found.", 404

    extension = document["filename"].rsplit(".", 1)[-1].lower()

    mime_types = {
        "pdf": "application/pdf",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg"
    }

    if extension not in mime_types:
        return "Preview is not available for this file type.", 400

    try:
        file_data = download_file(document["stored_name"])
    except Exception as error:
        print("Preview error:", error)
        return "File is missing.", 404

    response = make_response(file_data)
    response.headers["Content-Type"] = mime_types[extension]
    response.headers["Content-Disposition"] = "inline"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"

    return response


# Delete document
@app.route("/delete/<int:document_id>", methods=["POST"])
def delete(document_id):

    if "student_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()

    document = conn.execute(
        """
        SELECT * FROM documents
        WHERE id = ? AND student_id = ?
        """,
        (document_id, session["student_id"])
    ).fetchone()

    if document is None:
        conn.close()
        flash("Document not found.")
        return redirect(url_for("dashboard"))

    try:
        delete_file(document["stored_name"])

        conn.execute(
            """
            DELETE FROM documents
            WHERE id = ? AND student_id = ?
            """,
            (document_id, session["student_id"])
        )

        conn.commit()
        flash("Document deleted successfully!")

    except Exception as error:
        print("Delete error:", error)
        flash("Could not delete document.")

    finally:
        conn.close()

    return redirect(url_for("dashboard"))


# Logout
@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# File size error
@app.errorhandler(413)
def file_too_large(error):
    flash("File is too large. Maximum size is 10 MB.")
    return redirect(url_for("dashboard"))


# Run application
if __name__ == "__main__":
    create_table()
    app.run(debug=True, use_reloader=False)
