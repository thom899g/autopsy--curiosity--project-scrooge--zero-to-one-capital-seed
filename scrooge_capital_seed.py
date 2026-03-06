"""
Project Scrooge: Zero-to-One Capital Seed Generator
Fixed version with robust error handling and Firestore state management

Architectural Decisions:
1. Firebase Firestore chosen for state persistence (mission-critical requirement)
2. Circuit breaker prevents system overload during external API failures
3. Exponential backoff with jitter prevents thundering herd problem
4. Structured logging enables ecosystem monitoring and debugging
5. Type hints ensure maintainability and prevent runtime errors
"""

import asyncio
import logging
import os
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime
from enum import Enum
from typing import Optional, Dict, Any, List
from uuid import uuid4

# Third-party imports with validation
try:
    import firebase_admin
    from firebase_admin import credentials, firestore
    from google.cloud.firestore_v1.base_query import FieldFilter
    FIREBASE_AVAILABLE = True
except ImportError:
    FIREBASE_AVAILABLE = False
    logging.warning("firebase-admin not available, using in-memory state only")

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False
    logging.error("requests library not available")

# Type definitions for validation
class MissionStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"

class ErrorSeverity(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

@dataclass
class MissionState:
    """Immutable state container for mission persistence"""
    mission_id: str
    status: MissionStatus
    attempt_count: int
    last_error: Optional[str] = None
    error_severity: Optional[ErrorSeverity] = None
    created_at: datetime = None
    updated_at: datetime = None
    result_data: Optional[Dict[str, Any]] = None
    
    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.utcnow()
        if self.updated_at is None:
            self.updated_at = datetime.utcnow()

class CircuitBreaker:
    """Circuit breaker pattern for external API calls"""
    
    def __init__(self, failure_threshold: int = 5, reset_timeout: int = 60):
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.failure_count = 0
        self.last_failure_time = None
        self.state = "CLOSED"  # CLOSED, OPEN, HALF_OPEN
        
    def can_execute(self) -> bool:
        if self.state == "OPEN":
            if time.time() - self.last_failure_time > self.reset_timeout:
                self.state = "HALF_OPEN"
                return True
            return False
        return True
    
    def record_success(self):
        self.failure_count = 0
        self.state = "CLOSED"
        
    def record_failure(self):
        self.failure_count += 1
        self.last_failure_time = time.time()
        if self.failure_count >= self.failure_threshold:
            self.state = "OPEN"
            logging.error(f"Circuit breaker OPEN after {self.failure_count} failures")

class CapitalSeedGenerator:
    """
    Main orchestrator for capital seed generation with defensive programming patterns
    """
    
    def __init__(
        self,
        mission_id: Optional[str] = None,
        use_firestore: bool = True,
        max_retries: int = 3
    ):
        # Setup logging first
        self.setup_logging()
        
        self.mission_id = mission_id or str(uuid4())
        self.max_retries = max_retries
        self.circuit_breaker = CircuitBreaker()
        
        # Initialize Firestore if available and requested
        self.firestore_client = None
        if use_firestore and FIREBASE_AVAILABLE:
            try:
                self.initialize_firebase()
            except Exception as e:
                logging.error(f"Fire