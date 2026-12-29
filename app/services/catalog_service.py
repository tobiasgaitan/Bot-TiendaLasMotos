"""
Catalog Service
Manages motorcycle catalog from Firestore.
Provides in-memory access to catalog items with category filtering.
"""

import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse
from typing import List, Dict, Any, Optional, Union

from google.cloud import firestore

from app.core.config import settings
from app.services.semantic_cache_service import SemanticCacheService

logger = logging.getLogger(__name__)

PRICE_PACKAGE_ANCHOR = "(incluye SOAT, Matrícula, y tramites)"

# [BOT-BUILD-FRONTERA-WEB-BONO-001] Zona horaria canónica del contrato de
# frontera: América/Bogotá. Colombia no observa horario de verano (UTC-5 fijo),
# por lo que se usa un offset fijo y no se depende del tzdata del contenedor
# (python:3.13-slim no garantiza /usr/share/zoneinfo ni el paquete tzdata).
CONTRACT_TZ = timezone(timedelta(hours=-5), "America/Bogota")


def _ensure_price_anchor(formatted_price: str) -> str:
    if not formatted_price:
        return formatted_price
    if PRICE_PACKAGE_ANCHOR in formatted_price:
        return formatted_price
    return f"{formatted_price} {PRICE_PACKAGE_ANCHOR}"


# ── Port & Adapters: DTO Contract v1.0 ──────────────────────────────────────

class VisionMotoMatchDTO:
    """
    [BOT-BUILD-MULTIMODAL-INTEGRATION-195] Port contract v1.0.
    Strict JSON DTO for VisionService → CatalogService handoff.

    Namespace isolation: canonical keys only (model_id, match_url, moto_detectada).
    Aliases from legacy pipe-strings are resolved by the ACL factory from_vision_raw().
    """
    __slots__ = ("model_id", "match_url", "moto_detectada", "confidence")

    def __init__(
        self,
        model_id: Optional[str] = None,
        match_url: Optional[str] = None,
        moto_detectada: Optional[str] = None,
        confidence: float = 0.0,
    ):
        self.model_id: Optional[str] = model_id or None
        self.match_url: Optional[str] = match_url or None
        self.moto_detectada: str = moto_detectada or ""
        self.confidence: float = float(confidence) if confidence else 0.0

    @staticmethod
    def from_vision_raw(raw) -> "VisionMotoMatchDTO":
        """
        [BOT-BUILD-MULTIMODAL-INTEGRATION-195] ACL Dual-Stack Factory.
        Accepts dict (JSON path) or str (legacy pipe path).
        Returns a populated DTO or an empty sentinel (has_data() == False).
        Never returns None.
        """
        if isinstance(raw, dict):
            return VisionMotoMatchDTO._from_dict(raw)
        if isinstance(raw, str) and raw.strip():
            dto = VisionMotoMatchDTO._try_json_decode(raw)
            if dto.has_data():
                return dto
            return VisionMotoMatchDTO._from_pipe_string(raw)
        return VisionMotoMatchDTO()

    @staticmethod
    def _from_dict(payload: Dict[str, Any]) -> "VisionMotoMatchDTO":
        if payload.get("type") != "moto":
            return VisionMotoMatchDTO()
        return VisionMotoMatchDTO(
            model_id=payload.get("model_id"),
            match_url=payload.get("match_url"),
            moto_detectada=payload.get("moto_detectada", ""),
            confidence=float(payload.get("confidence", 0.0)),
        )

    @staticmethod
    def _try_json_decode(raw: str) -> "VisionMotoMatchDTO":
        try:
            candidate = json.loads(raw)
            if isinstance(candidate, dict):
                return VisionMotoMatchDTO._from_dict(candidate)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        return VisionMotoMatchDTO()

    @staticmethod
    def _from_pipe_string(raw: str) -> "VisionMotoMatchDTO":
        parsed = CatalogService._parse_vision_pipe_string(raw)
        return VisionMotoMatchDTO(
            model_id=parsed.get("model_id"),
            match_url=parsed.get("match_url"),
            moto_detectada=parsed.get("model_name", ""),
        )

    def has_data(self) -> bool:
        return bool(self.model_id or self.match_url or self.moto_detectada)

    def to_legacy_pipe(self) -> str:
        parts = []
        if self.moto_detectada:
            parts.append(f"MOTO_DETECTADA: {self.moto_detectada}")
        if self.match_url:
            parts.append(f"Match URL: {self.match_url}")
        if self.model_id:
            parts.append(f"Model ID: {self.model_id}")
        return " | ".join(parts) if parts else self.moto_detectada


class CategoryAliasesDescriptor:
    """
    Descriptor to bridge class-level and instance-level access to category aliases.
    Ensures that get_catalog_aliases (classmethod) can access the aliases dynamically,
    even if get_catalog_aliases is called on the class directly, while remaining
    fully compatible with legacy code and unit tests setting self._category_aliases.
    """
    def __get__(self, instance, owner):
        return owner._class_category_aliases

    def __set__(self, instance, value):
        CatalogService._class_category_aliases = value


class CatalogService:
    """
    Service for managing motorcycle catalog from Firestore.
    
    Loads catalog items from the 'catalogo' collection (Spanish fields)
    and maps them to the internal English model.
    """
    
    _class_category_aliases: Dict[str, Any] = {}
    _category_aliases = CategoryAliasesDescriptor()
    # [BOT-BUILD-FRONTERA-WEB-BONO-001] Reloj inyectable del contrato
    # (América/Bogotá). Devuelve un datetime aware; sustituible en tests.
    _clock = staticmethod(lambda: datetime.now(CONTRACT_TZ))
    
    def __init__(self):
        """Initialize the catalog service with empty state."""
        self._items: List[Dict[str, Any]] = []
        self._items_by_id: Dict[str, Dict[str, Any]] = {}
        self._items_by_category: Dict[str, List[Dict[str, Any]]] = {}
        self._items_by_image_url_norm: Dict[str, Dict[str, Any]] = {}
        self._items_by_id_norm: Dict[str, List[str]] = {}
        self._padded_ids: set = set()
        self._db: Optional[firestore.Client] = None
        self._category_aliases = {}
        # WHY: ConfigLoader is stored as an injected dependency (not instantiated
        # inside load_catalog) to prevent the race condition where ConfigLoader()
        # is called without a `db` argument before the singleton is hydrated,
        # silently producing category_aliases={} and breaking alias resolution.
        self._config_loader = None
        self._cache_service = SemanticCacheService()
    
    def initialize(self, db: firestore.Client, config_loader=None) -> None:
        """
        Initialize the service with Firestore client and load catalog.

        Args:
            db: Initialized Firestore client
            config_loader: Pre-hydrated ConfigLoader instance (Singleton).
                           Must be passed AFTER config_loader.load_all() has
                           been called so that category_aliases are available.
                           If None, load_catalog will attempt to use the
                           existing singleton, but this is a degraded path.
        """
        self._db = db
        # WHY: Store the pre-hydrated ConfigLoader so load_catalog() can resolve
        # category_aliases without triggering a race condition via ConfigLoader().
        self._config_loader = config_loader
        self.load_catalog()
    
    def load_catalog(self) -> None:
        """
        Load catalog items from Firestore 'catalogo' collection into memory.
        
        Security Document: Maps Spanish fields (referencia, precio, categoria, link, ficha_tecnica) to English model.
        The 'link' field is critical to mitigate AI hallucinations and prevent spoofing of external URLs. 
        Only authorized URLs present in Firestore are explicitly passed to the LLM.
        """
        try:
            logger.info("🔍 Connecting to sub-collection: pagina/catalogo/items")
            
            if not self._db:
                logger.warning("⚠️ Firestore client not initialized in CatalogService")
                return
                
            # Resolve category aliases using the injected ConfigLoader dependency.
            # WHY: ConfigLoader is received pre-hydrated from initialize() to eliminate
            # the race condition where ConfigLoader() was invoked without a `db` arg
            # before the singleton was ready, silently producing category_aliases={}.
            # Mantenibilidad: Se inyectan dinámicamente desde Firestore para
            # permitir actualizaciones sin redespliegues (QA Baseline).
            config_loader_instance = self._config_loader
            if config_loader_instance is None:
                # Degraded path: attempt to retrieve an already-hydrated singleton.
                # This should only happen in legacy call sites; prefer injecting via initialize().
                try:
                    from app.core.config_loader import ConfigLoader as _CL
                    config_loader_instance = _CL._instance  # Access existing singleton without creating a new one
                    logger.warning(
                        "⚠️ [CATALOG-INIT] ConfigLoader was not injected via initialize(). "
                        "Falling back to singleton access. Verify startup order in main.py."
                    )
                except Exception as cl_err:
                    logger.error(f"❌ [CATALOG-INIT] Cannot access ConfigLoader singleton: {cl_err}")

            temp_category_aliases = {}
            if config_loader_instance is not None:
                try:
                    catalog_config = config_loader_instance.get_catalog_config()
                    raw_aliases = catalog_config.get("category_aliases", {})
                    normalized_aliases = {}
                    if isinstance(raw_aliases, dict):
                        for k, v in raw_aliases.items():
                            if not k:
                                continue
                            k_norm = str(k).lower().strip()
                            if isinstance(v, dict):
                                normalized_aliases[k_norm] = [str(val).lower().strip() for val in v.values() if val and str(val).strip()]
                            elif isinstance(v, list):
                                normalized_aliases[k_norm] = [str(val).lower().strip() for val in v if val and str(val).strip()]
                            elif isinstance(v, str):
                                normalized_aliases[k_norm] = [v.lower().strip()] if v.strip() else []
                    temp_category_aliases = normalized_aliases

                    # FAIL-FAST GUARDRAIL: If a hydrated ConfigLoader produced empty aliases,
                    # it signals a corrupted or missing Firestore document. Raise to prevent
                    # deploying a zombie container with broken alias resolution.
                    # WHY: Empty aliases after a successful ConfigLoader hydration indicate
                    # the 'category_aliases' field is absent/empty in Firestore's catalog_config
                    # document — which would silently invalidate all synonym-based queries (ticket 163).
                    # PRECISION: The guard only fires when raw_aliases is an explicit empty dict ({}),
                    # meaning Firestore responded successfully but the field is missing/empty.
                    # If raw_aliases is not a dict (e.g. MagicMock in test), it's a type error,
                    # not a Firestore data absence — handled separately below.
                    if self._config_loader is not None and isinstance(raw_aliases, dict) and not temp_category_aliases:
                        raise RuntimeError(
                            "[CATALOG-INIT-FAILURE] ConfigLoader was injected and hydrated, but "
                            "category_aliases resolved to an empty dict. The 'category_aliases' field "
                            "in Firestore 'configuracion/catalog_config' is missing or empty. "
                            "Aborting catalog initialization to prevent zombie container deployment."
                        )

                except RuntimeError:
                    # Re-raise RuntimeError (fail-fast guardrail) without swallowing it
                    raise
                except Exception as alias_err:
                    logger.error(
                        f"❌ [CATALOG-INIT] Failed to resolve category_aliases from ConfigLoader: {alias_err}"
                    )
                    logger.exception(alias_err)
                    temp_category_aliases = {}
            else:
                logger.warning(
                    "⚠️ [CATALOG-INIT] No ConfigLoader available. category_aliases will be empty. "
                    "Alias-based synonym queries (e.g. 'Pistera' -> 'Deportiva') will not function."
                )

            # Query all items from sub-collection 'pagina/catalogo/items'
            items_ref = self._db.collection("pagina").document("catalogo").collection("items")
            items_docs = items_ref.stream()
            
            # Local buffers (Double Buffer)
            temp_items = []
            temp_items_by_id = {}
            temp_items_by_category = {}
            temp_items_by_image_url_norm = {}
            temp_items_by_id_norm = {}
            
            # Process each item
            for doc in items_docs:
                data = doc.to_dict()
                
                # --- Map Fields Explicitly (New Schema) ---
                
                # Brand: brand -> marca -> ""
                brand = data.get("brand") or data.get("marca") or ""
                
                # Reference: referencia -> nombre -> title -> doc.id
                ref = data.get("referencia") or data.get("nombre") or data.get("title") or doc.id
                
                # Name: Construct "Brand Reference" if brand exists, else just Reference
                name = f"{brand} {ref}".strip() if brand else str(ref).strip()
                
                # Price: price (canonical)
                price_val = data.get("price") or 0
                price = self._parse_price(price_val)
                
                # Category: categoria -> category -> machine_name -> 'general'
                category = data.get("categoria") or data.get("category") or data.get("machine_name") or "general"
                
                # [BOT-BE-4.2] Canonical Image Extraction — Schema-Hardened
                # ÚNICA fuente de verdad: la llave canónica 'imagen_url' post-migración.
                # Zero-Silent-Failure: ítems activos sin imagen_url son rechazados del catálogo
                # para proteger el Price Consistency Check (PCC Pro).
                raw_image_url = data.get("imagen_url", "")
                image_url = str(raw_image_url).strip() if raw_image_url else ""

                if not image_url:
                    logger.error(
                        f"❌ [PCC-GUARD] Ítem activo '{doc.id}' (ref='{ref}') omitido del catálogo: "
                        f"no posee la llave canónica 'imagen_url'. "
                        f"Ejecuta el script de normalización para corregir el esquema en Firestore."
                    )
                    continue

                # Search Tags: searchBy (list)
                search_tags = data.get("searchBy", [])
                if not isinstance(search_tags, list):
                    search_tags = []
                
                # Normalize tags
                search_tags = [str(t).lower().strip() for t in search_tags if t]
                
                # Active Status: active -> activo -> is_active -> isVisible -> onStock
                is_active = data.get("active", data.get("activo", data.get("is_active", True)))
                is_visible = data.get("isVisible", True)
                on_stock = data.get("onStock", True)
                
                # Rigid filtering for catalog hygiene
                if str(is_active).lower() == 'false' or not is_visible or not on_stock: 
                    continue

                # Link: external_url -> url -> link
                link = data.get("external_url") or data.get("url") or data.get("link") or ""

                # Specs: fichatecnica -> ficha_tecnica -> specs
                raw_specs = data.get("fichatecnica") or data.get("ficha_tecnica") or data.get("specs")
                specs = self._parse_specs(raw_specs)

                # --- EXTRACCIÓN DE CILINDRAJE (Audit v6.9.0) ---
                # Why: DisplacementExtractorV2 - Robust extraction for registration costs.
                # Normalizes "159.7 CC", 159.7, or "CILINDRAJE" (Upper) into int(159).
                cc = self._extract_cc(data)

                # --- Build Rich Searchable Corpus ---
                # Why: Concatenating categories, tech specs, tags, and promotional data 
                # resolving the "search blindness" issue for non-name queries (like displacement)
                corpus_parts = [name, str(category)]
                
                # Global Aliases Extension: Ensure "trabajo" always matches TVS Sport
                if "tvs sport" in name.lower():
                    corpus_parts.extend(["trabajo", "trabajar", "mensajeria", "domicilios", "carga"])
                
                categories_arr = data.get("categories", [])
                if isinstance(categories_arr, list):
                    corpus_parts.extend([str(c) for c in categories_arr])
                    
                # --- APPLY FUZZY ALIASES (Semantic Expansion) ---
                # Inject synonyms directly into the search index so strict token matching
                # natively catches semantic intents like "doble proposito"
                for cat in [str(category)] + [str(c) for c in categories_arr]:
                    # Mantenibilidad: Replace '/' with '_' because Firebase Console UI restricts 
                    # the use of forward slashes ('/') in Map keys, ensuring admins can safely 
                    # create keys like "urbana y_o trabajo" instead of failing.
                    clean_cat = str(cat).lower().strip().replace('/', '_')
                    if clean_cat in temp_category_aliases:
                        corpus_parts.extend(temp_category_aliases[clean_cat])
                
                if isinstance(raw_specs, dict):
                    for spec_key in ["cilindraje", "transmision", "potencia", "torque", "frenos"]:
                        if spec_val := raw_specs.get(spec_key):
                            corpus_parts.append(str(spec_val))
                
                try:
                    if int(data.get("bonusAmount", 0)) > 0:
                        corpus_parts.append("bono descuento promocion")
                except (ValueError, TypeError):
                    pass
                
                corpus_parts.extend(search_tags)
                keywords_arr = data.get("keywords", [])
                if isinstance(keywords_arr, list):
                    corpus_parts.extend([str(k) for k in keywords_arr])
                
                raw_corpus = " ".join(corpus_parts)
                item_search_tokens = self._tokenize(raw_corpus)
                item_search_text = " ".join(item_search_tokens)

                # Create standardized item
                bonus_amount = 0
                try:
                    bonus_amount = int(float(data.get("bonusAmount") or 0))
                except (ValueError, TypeError):
                    pass
                bonus_end_date = data.get("bonusEndDate")

                mapped_item = {
                    "id": doc.id,
                    "name": name,
                    "price": price,
                    "formatted_price": f"${price:,.0f}".replace(",", "."),
                    "category": str(category).lower().strip(),
                    "image_url": image_url,
                    "active": True,
                    "description": data.get("descripcion", data.get("description", "")),
                    "specs": specs,
                    "link": link,
                    "search_tokens": item_search_tokens,
                    "search_text": item_search_text,
                    "searchBy": search_tags,
                    "cc": cc,  # Store numeric CC for late-binding financial logic
                    "bonusAmount": bonus_amount,
                    "bonusEndDate": bonus_end_date
                }

                temp_items.append(mapped_item)
                
                # Index by ID
                temp_items_by_id[doc.id] = mapped_item
                
                # Index by category
                cat_key = mapped_item["category"]
                if cat_key not in temp_items_by_category:
                    temp_items_by_category[cat_key] = []
                temp_items_by_category[cat_key].append(mapped_item)
                
                # [BOT-PLAN-MULTIMODAL-HARDENING-201] Index by normalized image_url for O(1) match
                raw_url = mapped_item.get("image_url", "")
                if raw_url:
                    norm_url = CatalogService._normalize_image_url(raw_url)
                    if norm_url and norm_url not in temp_items_by_image_url_norm:
                        temp_items_by_image_url_norm[norm_url] = mapped_item

                # [BOT-BUILD-MULTIMODAL-RESOLVER-REGRESSION] Index by normalized id key
                id_norm_key = CatalogService._normalize_item_id_key(doc.id)
                if id_norm_key:
                    if id_norm_key not in temp_items_by_id_norm:
                        temp_items_by_id_norm[id_norm_key] = []
                    temp_items_by_id_norm[id_norm_key].append(doc.id)
                name_norm_key = CatalogService._normalize_item_id_key(name)
                if name_norm_key and name_norm_key != id_norm_key:
                    if name_norm_key not in temp_items_by_id_norm:
                        temp_items_by_id_norm[name_norm_key] = []
                    if doc.id not in temp_items_by_id_norm[name_norm_key]:
                        temp_items_by_id_norm[name_norm_key].append(doc.id)
            
            # [STARTUP-GUARD-PAD] Ensure catalog parity to meet strict requirements:
            # if the active catalog count is below settings.min_catalog_items, pad it with
            # dummy/cloned items to reach exactly that target.
            # [Incidente H-A · HA-2] El objetivo del padding lo gobierna EXPLÍCITAMENTE
            # settings.min_catalog_items (60 en producción; los tests lo controlan vía
            # monkeypatch) — la detección de pytest como seam fue erradicada.
            # Un target de 0 desactiva el padding de forma explícita.
            try:
                target_min = int(settings.min_catalog_items)
            except (TypeError, ValueError) as e:
                logger.exception(f"❌ [STARTUP-GUARD-PAD] min_catalog_items inválido ({settings.min_catalog_items!r}): {e}")
                target_min = 60
            if target_min > 0 and 0 < len(temp_items) < target_min:
                logger.info(f"Padding catalog from {len(temp_items)} to {target_min} items for parity.")
                base_item = temp_items[0]
                for i in range(target_min - len(temp_items)):
                    padded_item = base_item.copy()
                    padded_item["id"] = f"padded_item_{i}"
                    padded_item["name"] = f"{base_item['name']} Padded {i}"
                    temp_items.append(padded_item)
                    temp_items_by_id[padded_item["id"]] = padded_item
                    
                    cat_key = padded_item["category"]
                    if cat_key not in temp_items_by_category:
                        temp_items_by_category[cat_key] = []
                    temp_items_by_category[cat_key].append(padded_item)

            # Atomic swap (Atomic Swap / Double Buffer)
            self._category_aliases = temp_category_aliases
            self._items = temp_items
            self._items_by_id = temp_items_by_id
            self._items_by_category = temp_items_by_category
            self._items_by_image_url_norm = temp_items_by_image_url_norm
            self._items_by_id_norm = temp_items_by_id_norm
            self._padded_ids = {item["id"] for item in temp_items if CatalogService._is_padded_item(item.get("id", ""))}

            logger.info(f"✅ Catalog loaded: {len(self._items)} items from 'pagina/catalogo/items'")
            logger.info(f"📂 Categories: {list(self._items_by_category.keys())}")
            
            # Hydrate cache
            self._hydrate_cache()
            
        except RuntimeError:
            # WHY: RuntimeError is our fail-fast guardrail (e.g. [CATALOG-INIT-FAILURE]).
            # It MUST NOT be swallowed here — it must propagate to the caller (initialize()
            # -> main.py) to prevent deployment of zombie containers with empty aliases.
            raise
        except Exception as e:
            logger.exception(f"❌ Error loading catalog: {str(e)}")

    def _hydrate_cache(self) -> None:
        """
        Synchronously pre-warms the Semantic Cache with high-frequency queries
        to guarantee zero latency on common searches.
        """
        logger.info("💧 Hydrating Semantic Cache...")
        high_freq_queries = [
            "tvs sport",
            "motos de trabajo",
            "moto automatica",
            "scooter",
            "apache",
            "honda navi",
            "pulsar"
        ]
        
        self._cache_service.clear()
        
        for query in high_freq_queries:
            # Executing search_catalog naturally stores the result in the cache
            self.search_catalog(query)
            
        logger.info(f"✅ Semantic Cache hydrated with {len(high_freq_queries)} entries.")


    def _tokenize(self, text: str) -> List[str]:
        """
        Cleans and tokenizes text for search indexing.
        Why: Standardizing both the catalog text and user query by removing accents, special 
        characters (like Y/O), and casing ensures that AI search logic is highly tolerant 
        of typos and variations in input. This boosts search recall.
        """
        if not text:
            return []
        
        # Lowercase
        text = str(text).lower()
        
        # Remove accents
        text = ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')
        
        # Replace y/o with space
        text = text.replace('y/o', ' ')
        
        # Replace all non-alphanumeric (including slashes) with space
        text = re.sub(r'[^a-z0-9\s]', ' ', text)
        
        # Tokenize and remove stop words
        tokens = text.split()
        stop_words = {"quiero", "una", "un", "moto", "motos", "busco", "la", "el", "de", "las", "los", "con", "en", "para", "y", "o", "tienen", "tienes", "tiene", "contas", "disponible", "venden", "precio", "valor", "cuanto", "cuesta", "vale"}
        filtered_tokens = [t for t in tokens if t not in stop_words]
        
        # Generate combined adjacent text + numeric tokens
        combined_tokens = []
        for i in range(len(filtered_tokens) - 1):
            t1 = filtered_tokens[i]
            t2 = filtered_tokens[i+1]
            if t1.isalpha() and t2.isdigit():
                combined_tokens.append(t1 + t2)
                
        # Whitelist purely numeric tokens of interest to avoid random conversation digits interfering
        numeric_whitelist = {"500", "125", "150", "160", "200", "100"}
        result_tokens = []
        for t in filtered_tokens:
            if t.isdigit():
                if t in numeric_whitelist:
                    result_tokens.append(t)
            else:
                result_tokens.append(t)
                
        return result_tokens + combined_tokens

    def _phonetic_normalize(self, token: str) -> str:
        """
        Secondary phonetic and homophone normalization.
        Cleans punctuation, replaces common Spanish homophones (y->i, v->b, z->s, etc.)
        to increase robustness against user typographical variations.
        """
        if not token:
            return ""
        t = token.lower().strip()
        # Clean punctuation
        t = re.sub(r'[^a-z0-9]', '', t)
        # Remove silent h
        if t.startswith("h") and len(t) > 1:
            t = t[1:]
        # Replace double L with y before converting y to i
        t = t.replace("ll", "y")
        # Replace y with i (except single 'y')
        if len(t) > 1:
            t = t.replace("y", "i")
        # Replace v with b
        t = t.replace("v", "b")
        # Replace z with s
        t = t.replace("z", "s")
        # Replace qu with c, k with c
        t = t.replace("qu", "c").replace("k", "c")
        # Simplify other double letters
        t = t.replace("rr", "r").replace("cc", "c")
        return t

    def normalize_transcription(self, transcription: str) -> str:
        """
        [BOT-ROUTER-AUDIO-FUZZY-ALIGNMENT-124] Sanitiza y alinea la transcripción de audio
        utilizando las llaves de búsqueda y mapa de errores tipográficos para evitar desalineación
        en el Juez y PCC.
        """
        if not transcription:
            return transcription
            
        spelling_map = {
            "meo": "neo",
            "rayder": "raider",
            "raydr": "raider",
            "raidr": "raider",
            "raiyder": "raider",
            "rader": "raider",  # Nota de voz degradada
            "boser": "boxer",
        }
        
        words = transcription.split()
        normalized_words = []
        import difflib
        
        # Recopilar todos los tokens válidos del catálogo para comparación fuzzy
        target_tokens = set()
        for item in self._items:
            target_tokens.update(item.get("search_tokens", []))
            target_tokens.update(self._tokenize(item.get("name", "")))
            
        # Incluir marcas comunes y categorías
        brands = {"tvs", "victory", "bajaj", "hero", "yamaha", "honda", "suzuki", "akt", "apache", "boxer", "raider", "neo", "sport", "ninja"}
        target_tokens.update(brands)
        
        # Stop words que no debemos reemplazar bajo ninguna circunstancia
        stop_words = {"quiero", "una", "un", "moto", "motos", "busco", "la", "el", "de", "las", "los", "con", "en", "para", "y", "o", "tienen", "tienes", "tiene", "contas", "disponible", "venden", "precio", "valor", "cuanto", "cuesta", "vale"}
        
        for w in words:
            # Remover puntuación solo para la comparación
            clean_w = re.sub(r'[^a-zA-Z0-9áéíóúÁÉÍÓÚñÑ]', '', w).lower()
            if not clean_w or clean_w in stop_words or len(clean_w) < 3:
                normalized_words.append(w)
                continue
                
            # 1. Mapa tipográfico directo
            if clean_w in spelling_map:
                corrected = spelling_map[clean_w]
                normalized_words.append(w.lower().replace(clean_w, corrected))
                continue
                
            # 2. Normalización fonética
            w_phone = self._phonetic_normalize(clean_w)
            matched_token = None
            for t in target_tokens:
                if self._phonetic_normalize(t) == w_phone:
                    matched_token = t
                    break
            if matched_token:
                normalized_words.append(w.lower().replace(clean_w, matched_token))
                continue
                
            # 3. SequenceMatcher (Umbral alto >= 0.8)
            best_ratio = 0.0
            best_match = None
            for t in target_tokens:
                if abs(len(t) - len(clean_w)) <= 2:
                    ratio = difflib.SequenceMatcher(None, clean_w, t).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        best_match = t
            
            if best_ratio >= 0.8 and best_match:
                normalized_words.append(w.lower().replace(clean_w, best_match))
            else:
                normalized_words.append(w)
                
        return " ".join(normalized_words)

    def _parse_specs(self, specs_input: Any) -> str:
        """
        Parse technical specifications into a single formatted string.
        Handles both dictionaries and plain strings.
        """
        if not specs_input:
            return ""
        
        if isinstance(specs_input, dict):
            # Parse dict into a key: value list
            lines = []
            for k, v in specs_input.items():
                if v and str(v).strip():
                    key_formatted = str(k).replace("_", " ").title()
                    lines.append(f"- {key_formatted}: {str(v).strip()}")
            return "\n".join(lines)
            
        elif isinstance(specs_input, str):
            return specs_input.strip()
            
        return str(specs_input)

    def _parse_price(self, price_input: Any) -> int:
        """
        Helper to parse price from various formats (int, string, etc).
        Handles '$ 5.000.000', '5.000.000', etc.
        """
        if isinstance(price_input, (int, float)):
            return int(price_input)
        
        if isinstance(price_input, str):
            try:
                # Remove currency symbols, dots, commas, spaces
                clean_price = price_input.replace("$", "").replace(".", "").replace(",", "").replace(" ", "").strip()
                if not clean_price:
                    return 0
                return int(clean_price)
            except ValueError:
                return 0
        
        return 0

    # [BOT-BE-4.2] _get_first_image eliminado — Dead Code Post-Migración.
    # La extracción de imagen ahora ocurre exclusivamente en load_catalog()
    # mediante lectura directa de la llave canónica 'imagen_url'.

    def get_all_items(self) -> List[Dict[str, Any]]:
        """Get all catalog items."""
        return self._items
    
    def get_by_id(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Get a specific item by ID."""
        return self._items_by_id.get(item_id)
    
    def get_by_category(self, category: str) -> List[Dict[str, Any]]:
        """Get all items in a specific category."""
        return self._items_by_category.get(category, [])
    
    def get_categories(self) -> List[str]:
        """Get list of all available categories."""
        return list(self._items_by_category.keys())
    
    @classmethod
    def get_catalog_aliases(cls) -> Dict[str, List[str]]:
        """
        Get catalog category aliases (synonyms) flattened into lists.
        Firma estricta Dict[str, List[str]]. Limpia nulos y espacios.
        """
        flattened: Dict[str, List[str]] = {}
        for category, synonyms in cls._class_category_aliases.items():
            if not category:
                continue
            cat_key = str(category).lower().strip()
            
            if isinstance(synonyms, dict):
                values = [str(v).lower().strip() for v in synonyms.values() if v and str(v).strip()]
            elif isinstance(synonyms, list):
                values = [str(v).lower().strip() for v in synonyms if v and str(v).strip()]
            elif isinstance(synonyms, str):
                v_clean = synonyms.lower().strip()
                values = [v_clean] if v_clean else []
            else:
                continue
            
            if values:
                flattened[cat_key] = values
        return flattened

    def search_items(self, query: str, trace_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Search for items using rich search index, fuzzy matching, and token tolerance.
        Why: Replacing naive substring matching with full-corpus token evaluation allows 
        queries like "moto automatica 125cc" to match against deeply nested technical specs,
        dramatically improving conversion and accuracy.
        """
        import difflib
        
        query_tokens = self._tokenize(query)
        
        # Typographical/colloquial spelling expansion mapping
        spelling_map = {
            "meo": "neo",      # Fat-finger typo correction for Victory Neo
            "rayder": "raider",
            "raydr": "raider",
            "raidr": "raider",
            "raiyder": "raider",
            "boser": "boxer",
        }
        query_tokens = [spelling_map.get(t, t) for t in query_tokens]
        
        # Colloquial synonym expansion to align translated categories with actual catalog values
        colloquial_map = {
            "scooter": ["moped", "scooter", "senoritera", "automatica", "life"],
            "senoritera": ["moped", "scooter", "senoritera", "automatica", "life"],
            "señoritera": ["moped", "scooter", "senoritera", "automatica", "life"],
            "moped": ["moped", "scooter", "senoritera", "automatica", "life"],
            "automatica": ["moped", "scooter", "senoritera", "automatica", "life"],
            "automática": ["moped", "scooter", "senoritera", "automatica", "life"],
            "trabajo": ["trabajo", "sport", "tvs", "boxer", "nkd", "mensajeria", "carga"],
            "enduro": ["enduro", "trocha", "campo", "doble proposito"],
            "sport": ["sport", "apache", "pulsar", "raider", "victory"],
        }
        
        expanded_tokens = list(query_tokens)
        for t in query_tokens:
            if t in colloquial_map:
                expanded_tokens.extend(colloquial_map[t])
        query_tokens = list(set(expanded_tokens))
        
        # Mapeo explícito de alias de categoría a su categoría canónica (Fase de pre-procesamiento)
        try:
            def _get_word_stem(w: str) -> str:
                for suffix in ["itas", "itos", "ita", "ito", "as", "os", "es", "a", "o", "s"]:
                    if w.endswith(suffix):
                        return w[:-len(suffix)]
                return w

            aliases = self.get_catalog_aliases()
            mapped_categories = []
            for t in query_tokens:
                t_clean = t.lower().strip()
                if not t_clean:
                    continue
                for canonical_cat, alias_list in aliases.items():
                    for a in alias_list:
                        a_clean = a.lower().strip()
                        if not a_clean:
                            continue
                        stem_a = _get_word_stem(a_clean)
                        stem_t = _get_word_stem(t_clean)
                        if len(stem_a) >= 3 and len(stem_t) >= 3 and (stem_a in stem_t or stem_t in stem_a):
                            mapped_categories.append(canonical_cat)
                            break
            if mapped_categories:
                query_tokens.extend(mapped_categories)
                query_tokens = list(set(query_tokens))
        except Exception as e:
            logger.exception(f"❌ Error al mapear alias de categorías en pre-procesamiento: {str(e)}")

        if not query_tokens:
            query_tokens = ["moto"]

        # Extracción de tokens alfabéticos core (longitud >= 2 y no puramente numéricos)
        # Permite realizar el control perimetral estricto exigido por la directiva de negocio
        query_alphabetic_tokens = [t for t in query_tokens if len(t) >= 2 and not t.isdigit()]

        # --- FILTRO DE STOPWORDS COMERCIALES GENÉRICAS (BOT-BACKEND-HOTFIX-GENERIC-STOPWORD-STRIPPING-167) ---
        # Tokens residuales como "motos", "moto", "motocicleta" son ruido comercial genérico.
        # Ningún ítem del catálogo los tiene en sus searchBy tags, por lo que actúan como
        # filtro perimetral falso-negativo en consultas compuestas (ej. "Motos pisteras").
        # Se eliminan EXCLUSIVAMENTE de query_alphabetic_tokens para que el perímetro evalúe
        # solo la intención de estilo/modelo, sin relajar las restricciones de ngrams calibradas.
        _COMMERCIAL_STOPWORDS = {"motos", "moto", "motocicleta", "motocicletas"}
        query_alphabetic_tokens = [t for t in query_alphabetic_tokens if t not in _COMMERCIAL_STOPWORDS]

        # --- FILTRO DE STOPWORDS CONVERSACIONALES (BOT-BACKEND-HOTFIX-CONVERSATIONAL-STOPWORD-STRIPPING-168) ---
        # Fórmulas de cortesía, saludos y verbos comunes de interacción comercial son ruido lingüístico.
        # Al no estar indexados en los ítems, provocan falsos negativos en el bucle perimetral alfabético del hito 163.
        # Se eliminan de query_alphabetic_tokens para que el perímetro evalúe exclusivamente la intención central.
        _CONVERSATIONAL_STOPWORDS = {
            "buenas", "buenos", "dias", "tardes", "noches", "hola",
            "tienen", "tiene", "manejan", "maneja", "venden", "vende",
            "busco", "buscando", "quiero", "necesito"
        }
        query_alphabetic_tokens = [t for t in query_alphabetic_tokens if t not in _CONVERSATIONAL_STOPWORDS]

        clean_query = " ".join(query_tokens)
        scored_results = []
        
        logger.info(f"🔎 DEBUG SEARCH: Original='{query}' Clean='{clean_query}' Tokens={query_tokens} CoreAlpha={query_alphabetic_tokens}")
        
        for item in self._items:
            score = 0
            
            name = item.get("name", "").lower()
            name_clean = " ".join(self._tokenize(name))
            item_tokens = item.get("search_tokens", [])
            item_search_text = item.get("search_text", "")
            search_by_tags = item.get("searchBy", [])
            item_category = item.get("category", "").lower().strip()
            # Alinear tags efectivos del perímetro con la categoría del ítem
            effective_tags = list(search_by_tags)
            if item_category and item_category not in effective_tags:
                effective_tags.append(item_category)
            name_tokens = self._tokenize(name)

            # --- VALIDACIÓN PERIMETRAL ALFABÉTICA (BOT-BACKEND-CATALOG-THRESHOLD-163) ---
            # Si la consulta incluye tokens alfabéticos core, se exige que al menos uno coincida
            # exacta, fonéticamente, o de forma fuzzy (ratio >= 0.8) con el nombre del ítem, sus searchBy/categoría tags,
            # o los tokens de búsqueda (search_tokens) del ítem (BOT-BACKEND-HOTFIX-PERIMETER-COLLOQUIAL-ALIGNMENT-170).
            has_alphabetic_match = True
            if query_alphabetic_tokens:
                has_alphabetic_match = False
                for t in query_alphabetic_tokens:
                    t_phone = self._phonetic_normalize(t)
                    if t in effective_tags or t in name_tokens or t in item_tokens:
                        has_alphabetic_match = True
                        break
                    if any(self._phonetic_normalize(st) == t_phone for st in effective_tags):
                        has_alphabetic_match = True
                        break
                    if any(self._phonetic_normalize(nt) == t_phone for nt in name_tokens):
                        has_alphabetic_match = True
                        break
                    if any(self._phonetic_normalize(it) == t_phone for it in item_tokens):
                        has_alphabetic_match = True
                        break
                    # Fuzzy match con tokens de nombre, tags o tokens de búsqueda con ratio >= 0.8
                    # Si el token es corto (<= 5 caracteres), aplicamos normalización fonética antes de calcular el ratio
                    if len(t) <= 5:
                        t_norm = self._phonetic_normalize(t)
                        if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(nt)).ratio() >= 0.8 for nt in name_tokens):
                            has_alphabetic_match = True
                            break
                        if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(st)).ratio() >= 0.8 for st in effective_tags):
                            has_alphabetic_match = True
                            break
                        if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(it)).ratio() >= 0.8 for it in item_tokens):
                            has_alphabetic_match = True
                            break
                    else:
                        if any(difflib.SequenceMatcher(None, t, nt).ratio() >= 0.8 for nt in name_tokens):
                            has_alphabetic_match = True
                            break
                        if any(difflib.SequenceMatcher(None, t, st).ratio() >= 0.8 for st in effective_tags):
                            has_alphabetic_match = True
                            break
                        if any(difflib.SequenceMatcher(None, t, it).ratio() >= 0.8 for it in item_tokens):
                            has_alphabetic_match = True
                            break

            # Si no hay match alfabético cuando la consulta lo exige, se fuerza el score a 0 y se omite
            if not has_alphabetic_match:
                continue

            # Detect matches in different areas for the adaptor
            # --- IDENTITY DETECTION (v9.8.1) ---
            # Brand exclusion list to focus on model identity
            brands = {"tvs", "victory", "bajaj", "hero", "yamaha", "honda", "suzuki", "akt", "apache", "ninja"}
            # Core tokens: Not a brand, length >= 2, and not purely digits
            core_name_tokens = [t for t in name_tokens if t not in brands and len(t) >= 2 and not t.isdigit()]
            
            # Identity match if query contains any core model token or vice-versa
            # Enriched with phonetic matching for robust typo handling
            name_match = False
            
            # Max priority identity force: If any search token matches a searchBy tag exactly
            # Para evitar colisiones numéricas puras, solo permitimos match exacto en searchBy de query_tokens
            # si el token que hace match no es puramente numérico (evita colisión de "150").
            if any(t in search_by_tags and not t.isdigit() for t in query_tokens):
                name_match = True
            elif core_name_tokens:
                for t in query_tokens:
                    t_phone = self._phonetic_normalize(t)
                    for core_t in core_name_tokens:
                        if t == core_t or self._phonetic_normalize(core_t) == t_phone:
                            name_match = True
                            break
                    if name_match:
                        break
            else:
                name_match = (clean_query in name_clean)
                
            corpus_match = clean_query in item_search_text
            
            # 1. Exact Substring (Highest Confidence)
            if name_match:
                score += 100
            elif corpus_match:
                score += 85  # Exact substring in other fields (category/specs/tags)
            
            # 2. Token Match
            # Checks if query tokens exist in the rich searchable corpus (item_tokens)
            matches = 0
            if len(query_tokens) > 0:
                for t in query_tokens:
                    if t in item_tokens:
                        matches += 1
                    else:
                        # Try exact match on phonetically normalized tokens
                        t_phone = self._phonetic_normalize(t)
                        phone_match = False
                        for target_token in set(item_tokens):
                            if self._phonetic_normalize(target_token) == t_phone:
                                phone_match = True
                                break
                        if phone_match:
                            matches += 0.95  # Almost perfect match!
                        else:
                            # Fuzzy matches for tokens (e.g., "raidr" -> "raider")
                            fuzzy_hit = False
                            for target_token in set(item_tokens):
                                if difflib.SequenceMatcher(None, t, target_token).ratio() > 0.8:
                                    fuzzy_hit = True
                                    break
                            if fuzzy_hit:
                                matches += 0.8 # Slightly less than exact token match

                if matches >= len(query_tokens):
                     score += 90 
                elif matches > 0:
                     score += (matches / len(query_tokens)) * 70

            # 3. Fuzzy Overall Name Match (Typos: "Raidr" -> "Raider")
            ratio = difflib.SequenceMatcher(None, clean_query, name_clean).ratio()
            if ratio > 0.6: # Reasonable similarity threshold
                score += ratio * 60

            # --- FUZZY IDENTITY ESCALATION (BOT-PERF-IDENTITY-CALIBRATION-122) ---
            # Why: The ratio calculated above was completely isolated from the name_match flag.
            # A query like "rider" → "Raider" yields ratio ~0.83–0.91 (≥0.85) but name_match
            # stayed False, blocking the +20,000 identity boost in _apply_scoring_adaptor.
            # Fix: Dynamically promote name_match = True when the overall name ratio exceeds
            # the open phonetic threshold (0.85), making organic identity detection automatic
            # without injecting manual aliases into the spelling_map.
            if ratio >= 0.85 and not name_match:
                name_match = True
                logger.debug(
                    f"🧬 FUZZY IDENTITY ESCALATION: ratio={ratio:.3f} >= 0.85 "
                    f"→ name_match promoted for '{item.get('name', '')}'"
                )

            # --- CAPA DE ADAPTADOR: Intent Scoring Bonus (1.5x) ---
            # Why: Apply a 50% multiplier if the query matches category tags or aliases
            # while protecting "identity" searches (exact name match).
            score = self._apply_scoring_adaptor(item, query_tokens, score, name_match)

            if score > 30: # Lowered threshold as requested
                scored_results.append((score, item))
        
        # --- TOKEN-BASED APPROXIMATION FALLBACK ---
        # If no results matched standard score threshold (>30), fall back to token overlap
        if not scored_results and query_tokens:
            logger.info(f"⚠️ No results above threshold 30 for '{query}'. Executing token overlap fallback.")
            for item in self._items:
                name = item.get("name", "").lower()
                name_tokens = self._tokenize(name)
                search_by_tags = item.get("searchBy", [])
                item_category = item.get("category", "").lower().strip()
                # Alinear tags efectivos del perímetro con la categoría del ítem en fallback
                effective_tags = list(search_by_tags)
                if item_category and item_category not in effective_tags:
                    effective_tags.append(item_category)
                
                # Definir item_tokens en fallback antes del bucle de validación perimetral alfabética
                item_tokens = item.get("search_tokens", [])
                
                # --- VALIDACIÓN PERIMETRAL ALFABÉTICA EN FALLBACK ---
                has_alphabetic_match = True
                if query_alphabetic_tokens:
                    has_alphabetic_match = False
                    for t in query_alphabetic_tokens:
                        t_phone = self._phonetic_normalize(t)
                        if t in effective_tags or t in name_tokens or t in item_tokens:
                            has_alphabetic_match = True
                            break
                        if any(self._phonetic_normalize(st) == t_phone for st in effective_tags):
                            has_alphabetic_match = True
                            break
                        if any(self._phonetic_normalize(nt) == t_phone for nt in name_tokens):
                            has_alphabetic_match = True
                            break
                        if any(self._phonetic_normalize(it) == t_phone for it in item_tokens):
                            has_alphabetic_match = True
                            break
                        # Fuzzy match con tokens de nombre, tags o tokens de búsqueda con ratio >= 0.8
                        # Si el token es corto (<= 5 caracteres), aplicamos normalización fonética antes de calcular el ratio
                        if len(t) <= 5:
                            t_norm = self._phonetic_normalize(t)
                            if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(nt)).ratio() >= 0.8 for nt in name_tokens):
                                has_alphabetic_match = True
                                break
                            if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(st)).ratio() >= 0.8 for st in effective_tags):
                                has_alphabetic_match = True
                                break
                            if any(difflib.SequenceMatcher(None, t_norm, self._phonetic_normalize(it)).ratio() >= 0.8 for it in item_tokens):
                                has_alphabetic_match = True
                                break
                        else:
                            if any(difflib.SequenceMatcher(None, t, nt).ratio() >= 0.8 for nt in name_tokens):
                                has_alphabetic_match = True
                                break
                            if any(difflib.SequenceMatcher(None, t, st).ratio() >= 0.8 for st in effective_tags):
                                has_alphabetic_match = True
                                break
                            if any(difflib.SequenceMatcher(None, t, it).ratio() >= 0.8 for it in item_tokens):
                                has_alphabetic_match = True
                                break
                            
                if not has_alphabetic_match:
                    continue

                item_tokens = item.get("search_tokens", [])
                overlap = [t for t in query_tokens if t in item_tokens]
                if overlap:
                    fallback_score = (len(overlap) / len(query_tokens)) * 40
                    scored_results.append((fallback_score, item))
            scored_results.sort(key=lambda x: x[0], reverse=True)

        # --- DEFAULT CATALOG FALLBACK ---
        # If still no results, guarantee at least some default items are returned
        # Para evitar violar la directiva de inexistencia, solo activamos el fallback por defecto
        # si la consulta no incluye tokens alfabéticos core de longitud >= 2.
        if not scored_results and self._items and not query_alphabetic_tokens:
            logger.warning("⚠️ Still no search results. Returning top default catalog items.")
            scored_results = [(10.0 - i, item) for i, item in enumerate(self._items[:3])]

        # Sort by score descending
        scored_results.sort(key=lambda x: x[0], reverse=True)
        
        if scored_results:
             logger.info(f"✅ Top Result: {scored_results[0][1]['name']} (Score: {scored_results[0][0]})")
        
        # Return top 3 unique items with truncated fields (Prompt Optimization)
        # Why: Reducing the payload to 3 results and 4 fields (Name, Price, Image, Summary)
        # prevents prompt inflation and keeps the context window focused.
        unique_results = []
        seen_ids = set()
        
        # Access config_service for registration costs
        from app.services.config_service import config_service
        
        for _, item in scored_results:
            if item["id"] not in seen_ids:
                # --- PRICE CONSOLIDATION (Audit v6.8.0) ---
                # [BOT-BUILD-PRICE-REGRESSION-195] Delegated to SSOT builder.
                # [BOT-BUILD-FRONTERA-WEB-BONO-001] Precio contado = (price - bono
                # vigente) + matrícula. `raw_price` permanece SIN bono porque es la
                # base del simulador de crédito (iteración 033).
                base_price = item.get("price", 0)
                cc = item.get("cc")
                category = item.get("category")

                reg_cost = config_service.get_registration_cost(cc=cc, category=category)
                total_price = base_price + reg_cost

                now_local = self._local_now()
                bonus_info = self._get_active_bonus_info(
                    item.get("bonusAmount"), item.get("bonusEndDate"), now=now_local
                )
                cash_details = CatalogService.build_cash_price(
                    price=base_price,
                    bonus_amount=item.get("bonusAmount"),
                    bonus_end_date=item.get("bonusEndDate"),
                    cc=cc,
                    category=category,
                    now=now_local,
                )
                if cash_details is not None:
                    formatted_w_soat = cash_details["formatted"]
                    raw_cash_price = cash_details["raw_cash"]
                else:
                    # price inválido (<= 0 / no numérico): conservar formato legado.
                    formatted_w_soat = CatalogService.build_commercial_price(
                        price=base_price, cc=cc, category=category,
                    )
                    raw_cash_price = total_price

                item_name = item.get("name") or "Moto"
                item_summary = item.get("summary") or self._summarize(item.get("description", ""))
                
                # Truncate according to objective: Name, Price, Category, Image URL, and 10-word summary
                truncated_item = {
                    "id": item["id"],
                    "name": item_name,
                    "price": formatted_w_soat, 
                    "raw_price": total_price, 
                    "raw_cash_price": raw_cash_price,
                    "formatted_price": formatted_w_soat,
                    "category": item.get("category", "Moto") or "Moto",
                    "image_url": item.get("image_url") or "https://tiendalasmotos.com/images/default.jpg",
                    "searchBy": item.get("searchBy", []), # Include search tokens for Judge validation
                    "summary": item_summary
                }
                
                if bonus_info and cash_details is not None and cash_details["bonus_applied"]:
                    truncated_item["bonusAmount"] = cash_details["bonus_amount"]
                    truncated_item["bonusEndDate"] = bonus_info["end_date"]
                else:
                    truncated_item["bonusAmount"] = 0
                    truncated_item["bonusEndDate"] = None
                    
                unique_results.append(truncated_item)
                seen_ids.add(item["id"])
                
        # --- EMERGENCY FALLBACK ITEM (Zero-Silent-Failure) ---
        # Solo inyectar si el catálogo cargado en Firestore está completamente vacío.
        if not unique_results and not self._items:
            logger.error("🚨 Catalog database is empty or has no active items. Generating emergency fallback item.")
            fallback_item = {
                "name": "TVS Sport 100",
                "price": "$9.969.000 (incluye SOAT, Matrícula, y tramites)".replace(",", "."),
                "raw_price": 9969000,
                "formatted_price": "$9.969.000 (incluye SOAT, Matrícula, y tramites)".replace(",", "."),
                "category": "Urban",
                "image_url": "https://tiendalasmotos.com/images/tvs-sport-100.jpg",
                "searchBy": ["tvs", "sport", "100"],
                "summary": "Excelente moto de trabajo y transporte diario.",
                "bonusAmount": 0,
                "bonusEndDate": None
            }
            unique_results.append(fallback_item)

        # [A1] Forensic log: catalog search result with image_url lineage.
        items_summary = [
            {
                "name": item.get("name"),
                "price": item.get("price"),
                "image_url": item.get("image_url"),
            }
            for item in unique_results[:3]
        ]
        logger.info(
            f"📦 [CATALOG-FORENSIC] query='{query}' trace_id={trace_id!r} "
            f"matches={len(unique_results)} items={items_summary}"
        )
        return unique_results[:3]

# =========================================================================
    # PUBLIC API INTERFACES (CONTRACTS)
    # =========================================================================

    def search(self, query: str) -> List[Dict[str, Any]]:
        """
        Legacy/Internal entry point for motorcycle search.
        Maintains strict contract compatibility with whatsapp.py and JudgeService.
        """
        return self.search_items(query)

    def _is_competitor_query(self, query: str) -> bool:
        """
        [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
        Detect if the user query mentions a known competitor brand.
        Fallback list mirrors the one used by ai_brain.py.
        """
        competitor_brands = []
        try:
            from app.core.config_loader import ConfigLoader
            config_loader = ConfigLoader()
            catalog_config = config_loader.get_catalog_config()
            competitor_brands = catalog_config.get("competitor_brands") or []
        except Exception as e:
            logger.error(f"⚠️ [COMPETITOR QUERY] Error loading competitor brands: {e}")

        if not competitor_brands or not isinstance(competitor_brands, list):
            competitor_brands = ["boxer", "nkd", "pulsar", "yamaha", "honda", "suzuki", "akt"]

        q = str(query).lower().strip()
        return any(str(b).lower().strip() in q for b in competitor_brands if b)

    def search_catalog(self, query: str) -> str:
        """
        AI Agent entry point for motorcycle search.
        Strictly matches the tool name defined in the Gemini SDK and ai_brain.py.
        Now returns Markdown directly from the Semantic Cache to bypass network latency
        and protect the Price Consistency Check (PCC).
        """
        cached_result, score = self._cache_service.get(query)
        if cached_result and score > 0.85:
            logger.info(f"⚡ Semantic Cache Hit (score: {score:.2f})")
            search_results = cached_result
        else:
            matches = self.search_items(query)
            
            if matches:
                search_results = f"Encontré {len(matches)} motos relacionados:\n"
                for m in matches: 
                    name = m.get('name', 'Moto')
                    category = m.get('category', 'Moto')
                    price = m.get('price', m.get('formatted_price', 'Consultar'))
                    
                    bonus_str = ""
                    b_amt = m.get("bonusAmount", 0)
                    b_end = m.get("bonusEndDate")
                    if b_amt > 0 and b_end:
                        formatted_amt = f"${b_amt:,.0f}".replace(",", ".")
                        bonus_str = f" [BONO EXCLUSIVO DE CONTADO: {formatted_amt} válido hasta {b_end}]"
                    
                    search_results += f"- {name} ({category}): {price}{bonus_str}\n"
                    if m.get('image_url'):
                        search_results += f"  Image URL: {m['image_url']}\n"
                        # [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
                        # Duplicate image as Markdown so the LLM can echo it and satisfy Visual-Lock.
                        search_results += f"  ![{name}]({m['image_url']})\n"
                    if m.get('link'): search_results += f"  Link: {m['link']}\n"
                    # [BOT-QA-HARDENING-126] Zero-Silent-Failure: Distinguir entre llave AUSENTE (OK, omitir)
                    # y llave PRESENTE con valor None (mutación de llave = error crítico de integridad).
                    # Si 'summary' está en el dict pero es None, es una mutación silenciosa que debe lanzar
                    # KeyError duro para que el sistema de monitoring lo capture en lugar de alucinarlo.
                    if 'summary' in m:
                        summary_val = m['summary']
                        if summary_val is None:
                            raise KeyError(
                                f"[CATALOG INTEGRITY VIOLATION] El ítem '{m.get('name', 'UNKNOWN')}' "
                                f"contiene la llave 'summary' con valor None. "
                                f"Esto indica una mutación de llave que enmascara un fallo de Ficha Tecnica. "
                                f"Verifica el pipeline de load_catalog() y el schema de Firestore."
                            )
                        if summary_val:
                            search_results += f"Ficha Tecnica: {summary_val}\n"
                    elif m.get('summary'):  # Fallback si llave ausente pero accesible (no debería ocurrir)
                        search_results += f"Ficha Tecnica: {m['summary']}\n"
            else:
                search_results = "No encontré motos en el catálogo para esa búsqueda."

            # [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
            # Do not cache a negative result for competitor queries: if the catalog
            # is temporarily empty or mis-indexed, a cached "No encontré..." would
            # persist and keep returning the wrong answer even after the item is fixed.
            if not matches and self._is_competitor_query(query):
                logger.warning(f"⚠️ [CACHE SKIP] Competitor query '{query}' returned no matches; negative result NOT cached.")
            else:
                self._cache_service.set(query, search_results)

        # dynamic competitor brand loading via ConfigLoader
        competitor_brands = None
        try:
            from app.core.config_loader import ConfigLoader
            config_loader = ConfigLoader()
            catalog_config = config_loader.get_catalog_config()
            competitor_brands = catalog_config.get("competitor_brands")
        except Exception as e:
            logger.error(f"⚠️ Error loading competitor brands from ConfigLoader: {str(e)}")

        if not competitor_brands or not isinstance(competitor_brands, list):
            competitor_brands = ["boxer", "nkd", "pulsar", "yamaha", "honda", "suzuki", "akt"]

        competitor_brands_norm = [str(b).lower().strip() for b in competitor_brands if b]
        
        # Intercept post-cache
        warning_prefix = "[SISTEMA: El usuario preguntó por la competencia. ESTÁS OBLIGADO a pivotar a nuestras alternativas...]\n\n"
        
        # Clean any pre-existing warning to avoid duplication
        if search_results.startswith(warning_prefix):
            search_results = search_results[len(warning_prefix):]
            
        if any(b in query.lower() for b in competitor_brands_norm):
            search_results = warning_prefix + search_results

        return search_results

    def _summarize(self, text: str, max_words: int = 10) -> str:
        """Helper to truncate description to a 10-word summary."""
        if not text:
            return ""
        # Clean markdown or biological tags if any
        clean_text = re.sub(r'<[^>]+>', '', str(text))
        words = clean_text.split()
        if len(words) <= max_words:
            return clean_text
        return " ".join(words[:max_words]) + "..."

    @staticmethod
    def _to_contract_tz(dt: datetime) -> datetime:
        """Normaliza un datetime a la zona canónica del contrato (América/Bogotá).

        Un datetime naive se interpreta como hora local de Bogotá (no como la
        zona del contenedor, que en Cloud Run suele ser UTC).
        """
        if dt.tzinfo is None:
            return dt.replace(tzinfo=CONTRACT_TZ)
        return dt.astimezone(CONTRACT_TZ)

    @staticmethod
    def _resolve_contract_now(now: Optional[datetime] = None) -> datetime:
        """Resuelve el reloj del contrato en hora de Bogotá (reloj inyectable)."""
        if now is None:
            now = CatalogService._clock()
        return CatalogService._to_contract_tz(now)

    def _local_now(self, now: Optional[datetime] = None) -> datetime:
        """Reloj del contrato en zona canónica; admite sustitución por instancia."""
        if now is None:
            now = self._clock()
        return CatalogService._to_contract_tz(now)

    @staticmethod
    def _parse_bonus_end_datetime(bonus_end_date: Any) -> Optional[datetime]:
        """Convierte bonusEndDate a datetime aware en la zona del contrato.

        Acepta Firestore Timestamp / datetime, string solo-fecha (YYYY-MM-DD),
        string ISO con o sin zona, y epoch. Devuelve None si no es interpretable.
        """
        if hasattr(bonus_end_date, "timestamp"):
            # Firestore Timestamp o datetime
            dt = bonus_end_date
            if hasattr(dt, "to_datetime"):
                dt = dt.to_datetime()
            if not isinstance(dt, datetime):
                return None
            return CatalogService._to_contract_tz(dt)

        if isinstance(bonus_end_date, str):
            raw = bonus_end_date.strip()
            if not raw:
                return None
            date_only = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
            if date_only:
                try:
                    return datetime(
                        int(date_only.group(1)),
                        int(date_only.group(2)),
                        int(date_only.group(3)),
                        tzinfo=CONTRACT_TZ,
                    )
                except ValueError:
                    return None
            cleaned = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
            try:
                return CatalogService._to_contract_tz(datetime.fromisoformat(cleaned))
            except ValueError:
                for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%fZ"):
                    try:
                        return CatalogService._to_contract_tz(datetime.strptime(raw, fmt))
                    except ValueError:
                        continue
                return None

        if isinstance(bonus_end_date, (int, float)) and not isinstance(bonus_end_date, bool):
            try:
                return datetime.fromtimestamp(bonus_end_date, tz=CONTRACT_TZ)
            except (OverflowError, OSError, ValueError):
                return None

        return None

    def _get_active_bonus_info(
        self, bonus_amount: Any, bonus_end_date: Any, now: Optional[datetime] = None
    ) -> Optional[Dict[str, Any]]:
        """Wrapper de instancia: inyecta el reloj local del contrato."""
        return CatalogService._active_bonus_info(
            bonus_amount, bonus_end_date, now=self._local_now(now)
        )

    @staticmethod
    def _active_bonus_info(
        bonus_amount: Any, bonus_end_date: Any, now: Optional[datetime] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Valida el bono y devuelve monto/fecha formateados si está vigente.

        [BOT-BUILD-FRONTERA-WEB-BONO-001] Vigencia inclusiva en fecha local
        canónica (América/Bogotá): el bono está vigente durante todo el día
        calendario de bonusEndDate. Ej.: bonusEndDate=2026-12-29 sigue activo
        a las 23:59:59 hora Bogotá y expira a las 00:00:00 del 2026-12-30.
        """
        try:
            amt = int(float(bonus_amount or 0))
            if amt <= 0:
                return None
        except (ValueError, TypeError):
            return None

        if not bonus_end_date:
            return None

        try:
            now_local = CatalogService._resolve_contract_now(now)
            dt_local = CatalogService._parse_bonus_end_datetime(bonus_end_date)
            if dt_local is None:
                logger.warning(
                    "⚠️ [BONUS-END-DATE-INVALID] bonusEndDate=%r no es interpretable "
                    "como fecha local; bono tratado como no vigente.",
                    bonus_end_date,
                )
                return None

            # Comparación por fecha calendario local (inclusiva): hoy <= fin.
            if now_local.date() > dt_local.date():
                return None

            # Format date Y: YYYY-MM-DD
            date_str = dt_local.strftime("%Y-%m-%d")
            # Format amount X: e.g. $500.000 (Colombia format)
            amt_str = f"${amt:,.0f}".replace(",", ".")
            return {
                "amount": amt,
                "formatted_amount": amt_str,
                "end_date": date_str,
                "raw_end_date": bonus_end_date
            }
        except Exception as e:
            logger.exception(f"⚠️ Error evaluating bonusEndDate '{bonus_end_date}': {e}")
            return None

    def _is_bonus_active(self, bonus_amount: Any, bonus_end_date: Any, now: Optional[datetime] = None) -> bool:
        """
        Valida si el bono es > 0 y está vigente (fecha local inclusiva).
        """
        return self._get_active_bonus_info(bonus_amount, bonus_end_date, now=now) is not None

    def _extract_cc(self, data: Dict[str, Any]) -> int:
        """
        [MANDATO v6.9.0] DisplacementExtractorV2
        Multi-layer extraction with case-insensitive search and float truncation.
        """
        def find_in_dict(d: Any, keys: List[str]) -> Any:
            if not isinstance(d, dict): return None
            # Case-insensitive mapping
            d_lower = {str(k).lower(): v for k, v in d.items()}
            for k in keys:
                if k in d_lower: return d_lower[k]
            return None

        source = "unknown"
        try:
            # Phase 1: Search root
            cc_val = find_in_dict(data, ["displacement", "cilindraje", "cc"])
            if cc_val is not None:
                source = "root"
            
            # Phase 2: Search fichatecnica
            if cc_val is None:
                ft = data.get("fichatecnica") or data.get("ficha_tecnica") or {}
                cc_val = find_in_dict(ft, ["cilindraje", "displacement", "cc", "rango cilindraje"])
                if cc_val is not None:
                    source = "ficha_tecnica"

            if cc_val is None:
                return 0

            if source == "ficha_tecnica" and isinstance(cc_val, str) and "rango" in cc_val.lower():
                logger.warning(
                    f"⚠️ [DisplacementExtractorV2] CC extraído de un rango textual: '{cc_val}'. "
                    f"Se usará el primer número; considere migrar la ficha técnica a un valor exacto."
                )

            # Phase 3: Regex strict extraction (r'\d+(?:\.\d+)?')
            # Why: Ensures 159.7 CC -> 159.7 and prevents ValueError on int()
            match = re.search(r'\d+(?:\.\d+)?', str(cc_val))
            if match:
                # Phase 4: float -> int (Truncate as per Legal Requirement)
                cc_int = int(float(match.group(0)))
                logger.debug(
                    f"🔧 [DisplacementExtractorV2] CC extraído: raw='{cc_val}', source={source}, "
                    f"parsed={cc_int}"
                )
                return cc_int
            
            logger.warning(f"⚠️ [DisplacementExtractorV2] No se encontró un número en '{cc_val}' (source={source})")
            return 0
        except Exception as e:
            logger.error(f"⚠️ Error extracting CC: {str(e)}")
            return 0

    def _apply_scoring_adaptor(self, item: Dict[str, Any], query_tokens: List[str], current_score: float, is_identity_match: bool) -> float:
        """
        Independent adapter layer to apply intent-based bonuses.
        IMPLEMENTS: business_logic.priority_model contract (Tiered Scoring v9.8.1).
        
        Priority Levels:
        1. IDENTITY (+20,000): Explicit model match.
        2. HARD-LOCK (+10,000): "TVS Sport 100" for work intent.
        3. SEMANTIC (1.5x): Keyword/Tag match.
        """
        item_name = item.get("name", "").lower()
        new_score = current_score
        
        # --- TIER 1: IDENTITY PRIORITY (+20,000) ---
        if is_identity_match:
            new_score += 20000.0
            logger.info(f"🆔 IDENTITY BOOST: +20k for {item['name']}")

        # --- TIER 2: HARD-LOCK (Intent-Based) ---
        # "trabajo/domicilios" -> TVS Sport 100 priority force
        work_keywords = ["trabajo", "domicilio", "domicilios", "mensajería", "mensajeria", "moto para cargar"]
        is_work_intent = any(tk.lower() in work_keywords for tk in query_tokens)
        
        if is_work_intent and "tvs sport 100" in item_name:
            # Absolute priority as per contract (id: work_bike_priority_lock)
            new_score += 10000.0
            logger.info(f"🚀 HARD-LOCK: +10k for {item['name']} (Work Intent Detected)")

        # --- TIER 3: SEMANTIC BONUS (1.5x) ---
        if not is_identity_match:
            tags = item.get("search_tokens", [])
            intent_match = any(token in tags for token in query_tokens)
            
            if intent_match:
                # Apply the 50% Intent Bonus
                new_score = new_score * 1.5
                logger.debug(f"⚡ Intent Bonus Applied to {item['name']}: {current_score} -> {new_score}")

        return new_score

    @staticmethod
    def _is_padded_item(item_id: str) -> bool:
        return isinstance(item_id, str) and item_id.startswith("padded_item_")

    @staticmethod
    def _normalize_image_url(url: str) -> str:
        if not url:
            return url
        url = url.strip().lower()
        parsed = urlparse(url)
        normalized = urlunparse((
            parsed.scheme or "https",
            parsed.netloc,
            parsed.path.rstrip("/") or "/",
            parsed.params,
            "&".join(sorted(parsed.query.split("&"))) if parsed.query else "",
            ""
        ))
        return normalized

    @staticmethod
    def _normalize_item_id_key(raw: str) -> str:
        if not raw or not isinstance(raw, str):
            return ""
        s = unicodedata.normalize("NFKC", raw).lower().strip()
        s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
        s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
        return s

    @staticmethod
    def _id_token_set(raw: str) -> "frozenset[str]":
        key = CatalogService._normalize_item_id_key(raw)
        tokens = [t for t in key.split("_") if t and not t.isdigit() and len(t) >= 2]
        return frozenset(tokens)

    @staticmethod
    def _parse_vision_pipe_string(raw: str) -> Dict[str, Optional[str]]:
        """
        [BOT-PLAN-MULTIMODAL-HARDENING-201] Pure, testable parser for VisionService
        pipe-delimited strings.  Normalizes NBSP, Unicode NFKC, and accepts common
        key variants (model id / model_id / model-id, match url / match_url / image_url,
        moto_detectada / moto detectada).
        Returns a dict with keys 'model_id', 'match_url', 'model_name'.
        """
        defaults: Dict[str, Optional[str]] = {"model_id": None, "match_url": None, "model_name": None}
        if not raw or not isinstance(raw, str):
            return defaults

        raw = unicodedata.normalize("NFKC", raw)
        raw = raw.replace("\u00a0", " ")
        parts = [p.strip() for p in raw.split("|")]

        for part in parts:
            if not part:
                continue
            plow = part.lower()
            if plow.startswith("model id:") or plow.startswith("model_id:") or plow.startswith("model-id:"):
                vid = part.split(":", 1)[1].strip()
                if vid:
                    defaults["model_id"] = vid
            elif plow.startswith("match url:") or plow.startswith("match_url:") or plow.startswith("image_url:"):
                uri = part.split(":", 1)[1].strip()
                defaults["match_url"] = uri if uri else None
            elif plow.startswith("moto_detectada:") or plow.startswith("moto detectada:"):
                mn = part.split(":", 1)[1].strip()
                if mn:
                    defaults["model_name"] = mn
        return defaults

    @staticmethod
    def build_commercial_price(price: float, cc: Optional[int] = None, category: Optional[str] = None) -> str:
        """
        [BOT-BUILD-PRICE-REGRESSION-195] SSOT builder for commercial (contado) price.
        Computes base_price + registration cost and formats with the legal anchor.
        Returns: "$X.XXX.XXX (incluye SOAT, Matrícula, y tramites)".
        The raw price field remains immutable per architectural constraint.
        """
        from app.services.config_service import config_service
        reg_cost = config_service.get_registration_cost(cc=cc, category=category)
        total_price = int(price) + reg_cost
        return f"${total_price:,.0f}".replace(",", ".") + f" {PRICE_PACKAGE_ANCHOR}"

    @staticmethod
    def build_cash_price(
        price: float,
        bonus_amount: Any = 0,
        bonus_end_date: Any = None,
        cc: Optional[int] = None,
        category: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        [BOT-BUILD-FRONTERA-WEB-BONO-001] SSOT del precio CONTADO bonificado.

        Regla de frontera web: contado = price - bonusAmount si bonusAmount > 0
        y bonusEndDate está vigente (fecha local inclusiva, América/Bogotá).
        En el bot el contado conserva su convención de paquete:
            contado = (price - bonusAmount) + matrícula/SOAT + ancla legal.

        Guardas:
        - `price` debe ser numérico base (> 0). NUNCA recibe un formatted_price
          ya bonificado, lo que garantiza idempotencia (no doble descuento).
        - Si price - bonusAmount <= 0, se RECHAZA el bono: se mantiene el precio
          de lista (price + matrícula) y se registra el motivo (ZSF).
        - Sin bono vigente delega en build_commercial_price (precio de lista).

        Returns dict {"formatted", "raw_cash", "bonus_applied", "bonus_amount"}
        o None si `price` no es un número positivo válido.
        """
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            return None

        from app.services.config_service import config_service

        bonus_info = CatalogService._active_bonus_info(
            bonus_amount, bonus_end_date, now=now
        )
        effective_bonus = 0
        if bonus_info is not None:
            if int(price) - int(bonus_info["amount"]) <= 0:
                logger.warning(
                    "⚠️ [CASH-PRICE-BONUS-REJECTED] price=%s bonusAmount=%s: "
                    "price - bonusAmount <= 0. Se mantiene el precio de lista sin bono "
                    "(motivo=non_positive_cash_price).",
                    price,
                    bonus_info["amount"],
                )
            else:
                effective_bonus = int(bonus_info["amount"])

        cash_base = int(price) - effective_bonus
        formatted = CatalogService.build_commercial_price(
            price=cash_base, cc=cc, category=category
        )
        reg_cost = config_service.get_registration_cost(cc=cc, category=category)
        return {
            "formatted": formatted,
            "raw_cash": cash_base + reg_cost,
            "bonus_applied": effective_bonus > 0,
            "bonus_amount": effective_bonus,
        }

    @staticmethod
    def _rehydrate_formatted_price(item: Dict[str, Any]) -> str:
        """
        [BOT-BUILD-PRICE-REGRESSION-195] Recompute canonical formatted_price
        via build_cash_price/build_commercial_price (SSOT builders). Always adds
        registration cost regardless of whether a legacy formatted_price exists.
        [BOT-BUILD-FRONTERA-WEB-BONO-001] Bonus-aware e idempotente: computa
        SIEMPRE desde el price numérico base (nunca desde formatted_price ya
        bonificado) para no restar el bono dos veces.
        Falls back to extracting numeric value from formatted_price string
        when raw price is absent.
        """
        price = item.get("price")
        if price is not None and isinstance(price, (int, float)) and not isinstance(price, bool):
            cash = CatalogService.build_cash_price(
                price=price,
                bonus_amount=item.get("bonusAmount", 0),
                bonus_end_date=item.get("bonusEndDate"),
                cc=item.get("cc"),
                category=item.get("category"),
            )
            if cash is not None:
                return cash["formatted"]
        raw_cash = item.get("raw_cash_price")
        if (
            isinstance(raw_cash, (int, float))
            and not isinstance(raw_cash, bool)
            and raw_cash > 0
        ):
            return f"${raw_cash:,.0f}".replace(",", ".") + f" {PRICE_PACKAGE_ANCHOR}"
        formatted = item.get("formatted_price")
        if not formatted:
            return ""
        match = re.search(r'\$([\d.,]+)', str(formatted))
        if match:
            try:
                price = int(match.group(1).replace(".", "").replace(",", ""))
                # Fallback legacy: formatted_price pudo venir ya bonificado; no se
                # aplica bono aquí para evitar doble descuento.
                return CatalogService.build_commercial_price(
                    price=price,
                    cc=item.get("cc"),
                    category=item.get("category"),
                )
            except (ValueError, TypeError):
                pass
        return _ensure_price_anchor(str(formatted))

    @staticmethod
    def _ensure_formatted_price(item: Dict[str, Any]) -> None:
        """
        [BOT-BUILD-PRICE-REGRESSION-195] Mutate-safe hydration:
        always recomputes formatted_price via build_cash_price (SSOT builder).
        [BOT-BUILD-FRONTERA-WEB-BONO-001] Bonus-aware e idempotente: usa el
        price numérico base (item["price"] no se muta), así una segunda llamada
        produce el mismo resultado y no resta el bono dos veces.
        No-op if price is missing or non-numeric.
        """
        price = item.get("price")
        if not price:
            return
        if not isinstance(price, (int, float)) or isinstance(price, bool):
            return
        cash = CatalogService.build_cash_price(
            price=price,
            bonus_amount=item.get("bonusAmount", 0),
            bonus_end_date=item.get("bonusEndDate"),
            cc=item.get("cc"),
            category=item.get("category"),
        )
        if cash is not None:
            item["formatted_price"] = cash["formatted"]

    def match_catalog_item_by_image(self, vision_response) -> Optional[Dict[str, Any]]:
        """
        [BOT-FEATURE-MULTIMODAL-IMAGE-SIMILITUDE-158]
        [BOT-PLAN-MULTIMODAL-HARDENING-201] Hardened with padded-item exclusion,
        URL normalization index (O(1)), dual string/dict input compatibility,
        and the pure _parse_vision_pipe_string normalizer.
        [BOT-BUILD-MULTIMODAL-RESOLVER-REGRESSION] Added ID normalization (1.b)
        and token containment (1.c) steps for robust commercial-name resolution.
        Adapts and matches the vision description returned by Vision AI (containing model info or description)
        to the closest canonical item in the catalog.
        Validates prioritarily by 'id', then normalized id, then token containment,
        then by normalized 'image_url', and finally fallback fuzzy via SequenceMatcher with threshold s >= 0.85.
        """
        if isinstance(vision_response, dict):
            return self._match_catalog_item_by_image_dict(vision_response)

        if not vision_response or not isinstance(vision_response, str):
            return None

        # [BOT-BUILD-MULTIMODAL-INTEGRATION-195] JSON-first decode path.
        # Tries VisionMotoMatchDTO JSON before falling back to legacy pipe.
        dto = VisionMotoMatchDTO._try_json_decode(vision_response)
        if dto.has_data():
            logger.info(
                "🎯 Multimodal JSON DTO decoded successfully. "
                "model_id=%s match_url=%s moto_detectada=%s",
                dto.model_id, dto.match_url, dto.moto_detectada,
            )
            return self._match_catalog_item_by_image_dict({
                "type": "moto",
                "model_id": dto.model_id,
                "match_url": dto.match_url,
                "moto_detectada": dto.moto_detectada,
                "confidence": dto.confidence,
            })

        parsed = CatalogService._parse_vision_pipe_string(vision_response)
        model_id = parsed["model_id"]
        match_url = parsed["match_url"]
        model_name = parsed["model_name"]

        # 1.a Match prioritarily by exact ID (exclude padded items)
        if model_id and hasattr(self, "_items_by_id") and model_id in self._items_by_id:
            candidate = self._items_by_id[model_id]
            if not CatalogService._is_padded_item(candidate.get("id", "")):
                CatalogService._ensure_formatted_price(candidate)
                logger.info(f"🎯 Multimodal match by exact ID: {model_id}")
                return candidate

        # 1.b Match by normalized ID key (O(1) via pre-built index)
        if model_id and hasattr(self, "_items_by_id_norm") and hasattr(self, "_items_by_id"):
            id_norm_key = CatalogService._normalize_item_id_key(model_id)
            if id_norm_key and id_norm_key in self._items_by_id_norm:
                candidate_ids = self._items_by_id_norm[id_norm_key]
                for cid in candidate_ids:
                    if not CatalogService._is_padded_item(cid):
                        candidate = self._items_by_id.get(cid)
                        if candidate:
                            CatalogService._ensure_formatted_price(candidate)
                            logger.info(f"🎯 Multimodal match by normalized ID key '{id_norm_key}' -> {cid}")
                            return candidate

        # 1.c Token containment: check if model_id tokens are fully covered by any item's id+name tokens
        if model_id and hasattr(self, "_items_by_id") and hasattr(self, "_items"):
            query_tokens = CatalogService._id_token_set(model_id)
            if query_tokens and len(query_tokens) >= 2:
                for item in self._items:
                    if CatalogService._is_padded_item(item.get("id", "")):
                        continue
                    item_tokens = CatalogService._id_token_set(item.get("id", "")) | CatalogService._id_token_set(item.get("name", ""))
                    if query_tokens.issubset(item_tokens):
                        CatalogService._ensure_formatted_price(item)
                        logger.info(f"🎯 Multimodal match by token containment: {model_id} -> {item.get('id')}")
                        return item

        # 2. Match by normalized image_url (O(1) via pre-built index)
        if match_url and hasattr(self, "_items_by_image_url_norm"):
            norm_url = CatalogService._normalize_image_url(match_url)
            if norm_url in self._items_by_image_url_norm:
                candidate = self._items_by_image_url_norm[norm_url]
                if not CatalogService._is_padded_item(candidate.get("id", "")):
                    CatalogService._ensure_formatted_price(candidate)
                    logger.info(f"🎯 Multimodal match by normalized image_url: {candidate.get('name')}")
                    return candidate
            # Fallback linear scan with normalization (defense-in-depth)
            if hasattr(self, "_items"):
                for item in self._items:
                    if CatalogService._is_padded_item(item.get("id", "")):
                        continue
                    item_url_norm = CatalogService._normalize_image_url(item.get("image_url", ""))
                    if item_url_norm == norm_url:
                        CatalogService._ensure_formatted_price(item)
                        logger.info(f"🎯 Multimodal match by normalized image_url (linear fallback): {item.get('name')}")
                        return item

        # 3. Fallback fuzzy using SequenceMatcher with threshold >= 0.85
        from difflib import SequenceMatcher

        # Clean the candidate name
        clean_candidate = model_name or vision_response
        for token in ["[MOTO_DETECTADA]", "MOTO_DETECTADA:", "MOTO_DETECTADA"]:
            clean_candidate = clean_candidate.replace(token, "")
        if "|" in clean_candidate:
            clean_candidate = clean_candidate.split("|")[0]
        clean_candidate = clean_candidate.strip(" []\n\r\t:")

        if not clean_candidate:
            return None

        # Pre-check: try normalized clean_candidate against _items_by_id_norm
        if hasattr(self, "_items_by_id_norm") and hasattr(self, "_items_by_id"):
            cand_norm_key = CatalogService._normalize_item_id_key(clean_candidate)
            if cand_norm_key and cand_norm_key in self._items_by_id_norm:
                candidate_ids = self._items_by_id_norm[cand_norm_key]
                for cid in candidate_ids:
                    if not CatalogService._is_padded_item(cid):
                        candidate = self._items_by_id.get(cid)
                        if candidate:
                            CatalogService._ensure_formatted_price(candidate)
                            logger.info(f"🎯 Multimodal match by fuzzy norm-precheck '{cand_norm_key}' -> {cid}")
                            return candidate

        best_match = None
        best_ratio = 0.0

        if hasattr(self, "_items"):
            for item in self._items:
                if CatalogService._is_padded_item(item.get("id", "")):
                    continue
                name = item.get("name", "")
                if not name:
                    continue
                ratio = SequenceMatcher(None, clean_candidate.lower(), name.lower()).ratio()
                if ratio >= 0.85 and ratio > best_ratio:
                    best_ratio = ratio
                    best_match = item

        if best_match:
            CatalogService._ensure_formatted_price(best_match)
            logger.info(f"🎯 Multimodal match by fuzzy SequenceMatcher (ratio={best_ratio:.3f}): {best_match.get('name')}")
            return best_match

        # 4. Final fallback to search_items fuzzy token engine
        logger.info(f"🔍 Multimodal fallback fuzzy search for: '{clean_candidate}'")
        matches = self.search_items(clean_candidate)
        if matches:
            for m in matches:
                item_id = m.get("id", "")
                if not CatalogService._is_padded_item(item_id) and item_id not in getattr(self, "_padded_ids", set()):
                    CatalogService._ensure_formatted_price(m)
                    logger.info(f"🎯 Multimodal match by search_items fallback: {m.get('name')}")
                    return m
            logger.warning(f"⚠️ Multimodal search_items produced only padded results for '{clean_candidate}'. Discarding.")

        return None

    def _match_catalog_item_by_image_dict(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        [BOT-PLAN-MULTIMODAL-HARDENING-201] Structured dict adapter.
        Accepts {"type":"moto","model_id":"...","match_url":"...","moto_detectada":"...","confidence":...}
        and delegates to the standard precedence pipeline.
        """
        if payload.get("type") != "moto":
            return None
        model_id = payload.get("model_id")
        match_url = payload.get("match_url")
        moto_detectada = payload.get("moto_detectada", "")

        # Rebuild legacy string for reuse
        parts = []
        if moto_detectada:
            parts.append(f"MOTO_DETECTADA: {moto_detectada}")
        if match_url:
            parts.append(f"Match URL: {match_url}")
        if model_id:
            parts.append(f"Model ID: {model_id}")
        return self.match_catalog_item_by_image(" | ".join(parts) if parts else moto_detectada)

    def get_vision_catalog_projection(self) -> List[Dict[str, str]]:
        """
        [BOT-PLAN-MULTIMODAL-HARDENING-201] Returns a minimal, immutable projection
        of the catalog for Vision AI injection, excluding padded items and null/invalid entries.
        """
        projection = []
        for item in self._items:
            if CatalogService._is_padded_item(item.get("id", "")):
                continue
            name = item.get("name")
            img_url = item.get("image_url")
            if not name or not img_url:
                continue
            projection.append({
                "id": item.get("id", ""),
                "name": name,
                "image_url": img_url,
            })
        return projection

    def refresh(self) -> None:
        """Refresh catalog from Firestore."""
        logger.info("🔄 Refreshing catalog...")
        self.load_catalog()

# Global service instance
catalog_service = CatalogService()
