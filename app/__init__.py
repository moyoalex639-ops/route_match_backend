from flask import Flask, jsonify
from flask_cors import CORS

from config import Config
from app.extensions import db, migrate


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    migrate.init_app(app, db)
    CORS(app)  # open CORS since the Flutter apps call this from mobile, not a browser origin

    # Import models so Flask-Migrate can detect them
    from app import models  # noqa: F401

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    # Blueprints are registered here as we build each one
    from app.routes.routes_bp import routes_bp
    app.register_blueprint(routes_bp)

    from app.routes.operator_bp import operator_bp
    app.register_blueprint(operator_bp)

    from app.routes.geocode_bp import geocode_bp
    app.register_blueprint(geocode_bp)

    from app.routes.requests_bp import requests_bp
    app.register_blueprint(requests_bp)

    from app.routes.assistants_bp import assistants_bp
    app.register_blueprint(assistants_bp)

    from app.routes.whatsapp_bp import whatsapp_bp
    app.register_blueprint(whatsapp_bp)

    return app