"""Applicazione Flask del gestionale magazzino professionale.

Questo modulo crea l'applicazione, configura il database e definisce
le rotte principali per autenticazione, dashboard e gestione di
prodotti, clienti, movimenti e la generazione dei DDT.
"""

import os
from flask import Flask, render_template, request, redirect, url_for, flash, send_file
from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user,
)

from .models import db, User, Product, Client, Movement
from .utils import create_ddt_pdf


def create_app() -> Flask:
    """Crea e configura l'app Flask."""
    app = Flask(__name__, static_folder="static", template_folder="templates")

    # Configurazione generica
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "super-secret-key")
    # Per facilità di esempio usiamo SQLite; per produzione si consiglia PostgreSQL
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
        "DATABASE_URI", f"sqlite:///{os.path.join(os.path.dirname(__file__), 'magazzino.db')}"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Inizializza estensioni
    db.init_app(app)
    login_manager = LoginManager()
    login_manager.login_view = "login"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str):
        return User.query.get(int(user_id))

    # Crea tabelle e utente admin al primo avvio
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(username="admin").first():
            admin = User(username="admin", role="admin")
            admin.set_password("admin")
            db.session.add(admin)
            db.session.commit()

    # --- Rotte di autenticazione ---
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        error = None
        if request.method == "POST":
            username = request.form.get("username")
            password = request.form.get("password")
            user = User.query.filter_by(username=username).first()
            if user and user.check_password(password):
                login_user(user)
                return redirect(url_for("dashboard"))
            error = "Credenziali non valide."
        return render_template("login.html", error=error)

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("login"))

    # --- Dashboard ---
    @app.route("/")
    @app.route("/dashboard")
    @login_required
    def dashboard():
        # Statistiche base: numero prodotti, clienti, movimenti e scorte basse
        products = Product.query.all()
        clients = Client.query.all()
        movements = Movement.query.order_by(Movement.date.desc()).limit(5).all()
        low_stock = [p for p in products if p.low_stock]
        return render_template(
            "dashboard.html",
            products=products,
            clients=clients,
            movements=movements,
            low_stock=low_stock,
        )

    # --- Gestione prodotti ---
    @app.route("/products", methods=["GET", "POST"])
    @login_required
    def products_view():
        if request.method == "POST":
            barcode = request.form.get("barcode").strip()
            name = request.form.get("name").strip()
            price = float(request.form.get("price") or 0)
            quantity = int(request.form.get("quantity") or 0)
            min_stock = int(request.form.get("min_stock") or 0)
            if not barcode or not name:
                flash("Barcode e nome sono obbligatori", "error")
            else:
                existing = Product.query.filter_by(barcode=barcode).first()
                if existing:
                    flash("Esiste già un prodotto con questo barcode", "error")
                else:
                    prod = Product(barcode=barcode, name=name, price=price, quantity=quantity, min_stock=min_stock)
                    db.session.add(prod)
                    db.session.commit()
                    flash("Prodotto aggiunto", "success")
            return redirect(url_for("products_view"))
        products = Product.query.order_by(Product.name).all()
        return render_template("products.html", products=products)

    # --- Gestione clienti ---
    @app.route("/clients", methods=["GET", "POST"])
    @login_required
    def clients_view():
        if request.method == "POST":
            name = request.form.get("name").strip()
            company = request.form.get("company").strip() or None
            phone = request.form.get("phone").strip() or None
            email = request.form.get("email").strip() or None
            address = request.form.get("address").strip() or None
            if not name:
                flash("Il nome del cliente è obbligatorio", "error")
            else:
                client = Client(name=name, company=company, phone=phone, email=email, address=address)
                db.session.add(client)
                db.session.commit()
                flash("Cliente aggiunto", "success")
            return redirect(url_for("clients_view"))
        clients = Client.query.order_by(Client.name).all()
        return render_template("clients.html", clients=clients)

    # --- Gestione movimenti ---
    @app.route("/movements", methods=["GET", "POST"])
    @login_required
    def movements_view():
        products = Product.query.order_by(Product.name).all()
        clients = Client.query.order_by(Client.name).all()
        if request.method == "POST":
            mov_type = request.form.get("type")
            barcode = request.form.get("barcode")
            quantity = int(request.form.get("quantity") or 0)
            client_id = request.form.get("client_id")
            prod = Product.query.filter_by(barcode=barcode).first()
            if not prod or quantity <= 0:
                flash("Dati del movimento non validi", "error")
                return redirect(url_for("movements_view"))
            # per scarico serve cliente
            client = None
            if mov_type == "scarico":
                if not client_id:
                    flash("Specificare un cliente per lo scarico", "error")
                    return redirect(url_for("movements_view"))
                client = Client.query.get(int(client_id))
                if prod.quantity < quantity:
                    flash("Giacenza insufficiente per lo scarico", "error")
                    return redirect(url_for("movements_view"))
                prod.quantity -= quantity
            else:
                prod.quantity += quantity
            movement = Movement(
                type=mov_type,
                quantity=quantity,
                product=prod,
                client=client,
                user=current_user,
            )
            db.session.add(movement)
            db.session.commit()
            flash("Movimento registrato", "success")
            return redirect(url_for("movements_view"))
        # Per GET: mostra ultimi movimenti
        movs = Movement.query.order_by(Movement.date.desc()).all()
        return render_template(
            "movements.html",
            movements=movs,
            products=products,
            clients=clients,
        )

    # --- Generazione DDT ---
    @app.route("/ddt/<int:movement_id>")
    @login_required
    def ddt(movement_id: int):
        movement = Movement.query.get_or_404(movement_id)
        if movement.type != "scarico":
            flash("È possibile generare un DDT solo per i movimenti di scarico", "error")
            return redirect(url_for("movements_view"))
        filepath = create_ddt_pdf(movement, output_dir=os.path.join(os.path.dirname(__file__), "generated_docs"))
        return send_file(
            filepath,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=os.path.basename(filepath),
        )

    return app


# Istanza dell'app (necessaria per gunicorn)
app = create_app()

if __name__ == "__main__":
    # Avvia il server di sviluppo
    app.run(debug=True)