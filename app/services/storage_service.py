"""
Storage Service
Manages Google Cloud Storage for document uploads.
Provides infrastructure for future document handling (Cédula, Facturas).
"""

import hashlib
import logging
import uuid
from typing import Any, Dict, Optional

from google.cloud import storage

from app.core.config import settings

logger = logging.getLogger(__name__)


class StorageService:
    """
    Service for managing Cloud Storage operations.
    
    Initializes Storage client and manages default bucket
    for document uploads (future use: Cédula, Facturas, etc.).
    """
    
    def __init__(self):
        """Initialize the storage service with empty state."""
        self._client: Optional[storage.Client] = None
        self._bucket: Optional[storage.Bucket] = None
    
    def initialize(self, credentials=None) -> None:
        """
        Initialize the service and set up bucket.

        [BOT-IAM-ADC-MIGRATION-001] El cliente se crea por Application
        Default Credentials (ADC); el parámetro `credentials` se conserva
        solo por compatibilidad de firma y se ignora si se pasa.

        Args:
            credentials: (deprecated, ignorado) antes credenciales de
                Secret Manager; ya no se aceptan ni se leen.
        """
        try:
            if credentials is not None:
                logger.warning(
                    "⚠️ [STORAGE] initialize() recibió credenciales explícitas; "
                    "se ignoran (BOT-IAM-ADC-MIGRATION-001: ADC)."
                )
            logger.info("☁️  Initializing Cloud Storage client (ADC)...")

            # Initialize Storage client via ADC
            self._client = storage.Client(
                project=settings.gcp_project_id
            )
            
            # Get or create default bucket
            self._setup_bucket()
            
            logger.info("✅ Cloud Storage initialized successfully")
            
        except Exception as e:
            logger.error(f"❌ Error initializing Cloud Storage: {str(e)}")
            raise
    
    def _setup_bucket(self) -> None:
        """
        Set up the default bucket for document storage.
        Creates the bucket if it doesn't exist.
        """
        try:
            bucket_name = settings.storage_bucket
            
            # Try to get existing bucket
            try:
                self._bucket = self._client.get_bucket(bucket_name)
                logger.info(f"✅ Using existing bucket: {bucket_name}")
            except Exception as e:
                logger.info(f"⚠️ [STORAGE] Bucket {bucket_name} not found or inaccessible, attempting creation: {e}")
                # Bucket doesn't exist, create it
                logger.info(f"📦 Creating new bucket: {bucket_name}")
                self._bucket = self._client.create_bucket(
                    bucket_name,
                    location="US"
                )
                logger.info(f"✅ Bucket created: {bucket_name}")
                
        except Exception as e:
            logger.error(f"❌ Error setting up bucket: {str(e)}")
            raise
    
    def upload_document(
        self,
        file_bytes: bytes,
        content_type: str = "application/octet-stream"
    ) -> Dict[str, Any]:
        """
        Upload a document to Cloud Storage as a PRIVATE object.

        [BOT-SEC-DOCS-PRIV-IMPL-001] Los documentos de identidad nunca se
        publican: no se llama make_public() ni se persiste ninguna URL. El
        objeto recibe una clave opaca (UUID, sin teléfono, nombre ni tipo) y
        se devuelve una referencia privada con los metadatos necesarios para
        registrarla en Firestore; el acceso posterior lo concede un gateway
        autenticado (fuera de alcance de este cambio).

        Args:
            file_bytes: File content as bytes
            content_type: MIME type of the file

        Returns:
            Dict con doc_id, bucket, object_key, generation, content_type,
            size y sha256. Nunca contiene URLs.

        Note:
            Solo requiere storage.objects.create (upload_from_string ya
            puebla generation desde la respuesta); ningún permiso ACL.
        """
        try:
            doc_id = str(uuid.uuid4())
            object_key = f"documentos/{doc_id}"

            blob = self._bucket.blob(object_key)
            blob.upload_from_string(
                file_bytes,
                content_type=content_type
            )

            generation = blob.generation
            if not isinstance(generation, int) or isinstance(generation, bool):
                generation = None

            logger.info(f"✅ Document uploaded (private): {doc_id} size={len(file_bytes)}")

            return {
                "doc_id": doc_id,
                "bucket": self.get_bucket_name(),
                "object_key": object_key,
                "generation": generation,
                "content_type": content_type,
                "size": len(file_bytes),
                "sha256": hashlib.sha256(file_bytes).hexdigest(),
            }

        except Exception as e:
            logger.error(f"❌ Error uploading document: {str(e)}")
            raise
    
    def get_bucket_name(self) -> str:
        """
        Get the name of the default bucket.
        
        Returns:
            Bucket name
        """
        return self._bucket.name if self._bucket else settings.storage_bucket

    async def download_media(self, media_id: str) -> Optional[bytes]:
        """Download media from WhatsApp."""
        import httpx
        try:
            # WHY: single-source Graph API version (BOT-BUILD-REGRESSION-MULTIMODAL-01).
            # The previous hardcoded v25.0 claimed alignment with whatsapp_service.py,
            # but that service builds its URLs from settings.whatsapp_api_version.
            url = f"https://graph.facebook.com/{settings.whatsapp_api_version}/{media_id}"
            headers = {"Authorization": f"Bearer {settings.whatsapp_token}"}
            
            async with httpx.AsyncClient() as client:
                r1 = await client.get(url, headers=headers)
                r1.raise_for_status()
                media_url = r1.json().get("url")
                
                r2 = await client.get(media_url, headers=headers)
                r2.raise_for_status()
                return r2.content
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status in (401, 403):
                # Zero-Silent-Failures: credential rejection is FATAL and requires
                # WHATSAPP_TOKEN rotation. It must never be confused with a
                # transient network error.
                logger.critical(
                    f"🔥 [MEDIA-AUTH-FATAL] Meta rechazó la credencial de descarga "
                    f"(HTTP {status}) para media_id={media_id}. WHATSAPP_TOKEN expirado "
                    f"o inválido — se requiere rotación. Response: {e.response.text}"
                )
            else:
                logger.error(
                    f"❌ Error HTTP downloading media ({status}): {e.response.text}",
                    exc_info=True
                )
            return None
        except Exception as e:
            # Transient candidate (DNS, timeout, connection reset).
            logger.exception(f"❌ Error downloading media: {e}")
            return None


# Global service instance
storage_service = StorageService()
