# app/models.py
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Column, Integer, String, Text, Date, DateTime,
    Boolean, ForeignKey, UniqueConstraint, JSON, Index
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from app.database import Base
from datetime import datetime
import pytz

def get_eat_time():
    """Returns the current East Africa Time (EAT) without timezone offset for clean database storage."""
    eat = pytz.timezone('Africa/Nairobi')
    return datetime.now(eat).replace(tzinfo=None)

# ==========================================
# 1. LIVE CRIME REGISTRY & SUSPECT LOCKUPS
# ==========================================
class Crime_Reports(Base):
    __tablename__ = "crime_reports"
    __table_args__ = (
        UniqueConstraint('sd_ref', 'station', name='uix_sd_station'),
        {'extend_existing': True}
    )

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True, unique=True)
    sd_ref = Column(String, index=True) 
    region = Column(String, index=True)
    station = Column(String, index=True)
    date = Column(String)
    time = Column(String)
    offence = Column(String)
    category = Column(String, default="GENERAL CRIMES", index=True, nullable=True)
    narrative = Column(Text)
    status = Column(String, default="ACTIVE INVESTIGATION")
    suspects = Column(Integer, default=0)
     
    last_updated_by = Column(String)
    created_at = Column(DateTime, default=get_eat_time)

    # 🟢 LAST 4 COLUMNS: Case Logging Notifier Particulars & Dispatched Copy
    complainant_name = Column(String(150), nullable=True)
    client_phone = Column(String(50), nullable=True)
    client_email = Column(String(150), nullable=True)
    initial_notification_text = Column(Text, nullable=True)
    court_hearing_date = Column(String(50), nullable=True)

    suspect_details = relationship("Suspect_Lockup", back_populates="crime_report", cascade="all, delete-orphan")

    statements = relationship("Case_Statements", back_populates="crime_report", cascade="all, delete-orphan")

class Suspect_Lockup(Base):
    __tablename__ = "suspect_lockup"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("crime_reports.id", ondelete="CASCADE"), nullable=False)
    
    name = Column(String, nullable=False)
    sex = Column(String, default="MALE")
    age = Column(Integer, nullable=True)
    tribe = Column(String, nullable=True)
    nationality = Column(String, nullable=True)
    residence = Column(String, nullable=True)
    contact = Column(String, nullable=True)
    mental_health_status = Column(String, default="NORMAL")
    photo_url = Column(Text, nullable=True)
    
    created_at = Column(DateTime, default=get_eat_time)

    crime_report = relationship("Crime_Reports", back_populates="suspect_details")

class Case_Statements(Base):
    __tablename__ = "case_statements"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("crime_reports.id", ondelete="CASCADE"), nullable=False)
    
    statement_category = Column(String(50), nullable=False) # COMPLAINANT, WITNESS, ACCUSED, REFERENCE_UPGRADE
    person_name = Column(String(150), nullable=False)
    date_recorded = Column(String(20))
    time_recorded = Column(String(20))
    place_recorded = Column(String(100))
    sd_ref = Column(String(50))
    content = Column(Text, nullable=False)
    recorded_by = Column(String(150))
    
    created_at = Column(DateTime, default=get_eat_time)

    crime_report = relationship("Crime_Reports", back_populates="statements")

# ==========================================
# 2. DISRUPTIVE & AGRICULTURAL STATISTICS
# ==========================================
class Operational_Statistics(Base):
    __tablename__ = "operational_statistics"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True, unique=True)
    region = Column(String, index=True)
    station = Column(String, index=True)
    date = Column(String, index=True)
    arrested = Column(Integer, default=0)
    given_bond = Column(Integer, default=0)
    cautioned = Column(Integer, default=0)
    
    # 🟢 Granular station daily tracking fields (REVISED DIV TEMPLATE)
    pending_court_prev_ops = Column(Integer, default=0)
    pending_court_today_ops = Column(Integer, default=0)
    taken_to_court_prev_lockup = Column(Integer, default=0)
    taken_to_court_today_ops = Column(Integer, default=0)
    
    # Standard / Fallback summary fields for Regional Rollups
    pending_court = Column(Integer, default=0)
    taken_to_court = Column(Integer, default=0)
    
    released = Column(Integer, default=0)
    remanded = Column(Integer, default=0)
    convicted = Column(Integer, default=0)
    
    last_updated_by = Column(String)
    created_at = Column(DateTime, default=get_eat_time)


class AgricCrimeStatistics(Base):
    __tablename__ = "agric_crimes_statistics"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, nullable=True)
    region = Column(String, nullable=False)
    station = Column(String, nullable=False)
    date = Column(Date, nullable=False)
    arrested = Column(Integer, default=0)
    given_bond = Column(Integer, default=0)
    cautioned = Column(Integer, default=0)
    pending_court = Column(Integer, default=0)
    taken_to_court = Column(Integer, default=0)
    released = Column(Integer, default=0)
    remanded = Column(Integer, default=0)
    convicted = Column(Integer, default=0)
    last_updated_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 3. SUCCESS STORIES
# ==========================================
class Success_Stories(Base):
    __tablename__ = "success_stories"
    __table_args__ = {'extend_existing': True}
    
    sn = Column(Integer, primary_key=True, index=True) 
    date = Column(String)
    time = Column(String)
    region = Column(String)
    station = Column(String)
    category = Column(String, default="GENERAL CRIMES", index=True, nullable=True)
    narrative = Column(Text, nullable=False)
    status = Column(String, default="COMPLETED / SUCCESS")
    photo_url = Column(String, nullable=True)
    last_updated_by = Column(String)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 4. REGIONAL ESTABLISHMENTS
# ==========================================
class Establishments(Base):
    __tablename__ = "establishments"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True)
    region = Column(String, index=True)
    division = Column(String, index=True)
    station = Column(String, index=True)
    personnel_in_station = Column(Integer, default=0)
    sub_station = Column(String, nullable=True)
    personnel_in_sub_station = Column(Integer, default=0)
    post = Column(String, nullable=True)
    personnel_in_post = Column(Integer, default=0)
    booths = Column(Integer, default=0)
    personnel_in_booth = Column(Integer, default=0)
    installed_by = Column(String, nullable=True)
    location = Column(String, nullable=True)
    status = Column(String, default="OPERATIONAL")
    comment = Column(Text, nullable=True)
    last_updated_by = Column(String)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 5. NOMINAL ROLL (Personnel Registry)
# ==========================================
class NominalRoll(Base):
    __tablename__ = "nominal_roll"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sn = Column(Integer, nullable=True)
    f_num = Column(String, index=True)
    rank = Column(String)
    name = Column(String)
    sex = Column(String)
    position = Column(String)
    dob = Column(Date)
    doe = Column(Date)
    do_post = Column(Date)
    do_pro = Column(Date)
    contact = Column(String)
    educ_level = Column(String)
    ipps = Column(String)
    tin = Column(String)
    nin = Column(String)
    home_dist = Column(String)
    tribe = Column(String)
    acc_no = Column(String)
    bank_branch = Column(String)
    station = Column(String)
    district = Column(String)
    region = Column(String)
    section = Column(String)
    dir = Column(String)
    
    reintegration_reason = Column(String, nullable=True)

    email = Column(String(255), nullable=True)
    last_reminded_at = Column(DateTime, nullable=True) 
    
    status = Column(String)
    last_updated_by = Column(String)
    created_at = Column(DateTime, server_default=func.now())

# ==========================================
# 6. NOMINAL ROLL ARCHIVE
# ==========================================
class NominalRollArchive(Base):
    __tablename__ = "nominal_roll_archive"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, nullable=True)
    fnum = Column(String, index=True)
    rank = Column(String)
    name = Column(String)
    sex = Column(String)
    position = Column(String)
    dob = Column(Date)
    doe = Column(Date)
    dopost = Column(Date) 
    dopro = Column(Date)  
    contact = Column(String)
    educlevel = Column(String) 
    ipps = Column(String)
    tin = Column(String)
    nin = Column(String)
    homedist = Column(String) 
    tribe = Column(String)
    accno = Column(String)    
    bankbranch = Column(String) 
    station = Column(String)
    district = Column(String)
    region = Column(String)
    section = Column(String)
    dir = Column(String)
    status = Column(String)
    last_updated_by = Column(String)
    created_at = Column(DateTime)
    archive_reason = Column(String, nullable=True)
    archive_date = Column(DateTime, server_default=func.now())

# ==========================================
# 7. USER ACCOUNTS
# ==========================================
class Users(Base):
    __tablename__ = "users"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    fnum = Column("fNum", String, unique=True, index=True, nullable=False)   
    rank = Column(String, nullable=True)
    name = Column(String, nullable=False)
    sex = Column(String, default="MALE")
    ipps = Column(String, unique=True, nullable=True)
    nin = Column(String, unique=True, nullable=True)  
    region = Column(String, nullable=False)
    division = Column(String, nullable=True)
    station = Column(String, nullable=False)
    position = Column(String, nullable=True)
    email = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    hashed_password = Column(String, nullable=False)
    role = Column(String, default="USER")
    status = Column(String(32), default="ACTIVE", nullable=False)
    is_approved = Column(Boolean, default=False)
    profile_photo_path = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)
    permissions = Column(JSON, default=dict)
    last_active_at = Column(DateTime, nullable=True)
    comments = Column(Text, nullable=True) 
    policy_accepted = Column(Boolean, default=False, nullable=False)
    policy_accepted_at = Column(DateTime, nullable=True)

# ==========================================
# 8. SYSTEM AUDIT & ACTIVITY LOGS
# ==========================================
class Modification_Requests(Base):
    __tablename__ = "modification_requests"
    __table_args__ = {'extend_existing': True} 
    
    id = Column(Integer, primary_key=True, index=True)
    fnum = Column(String, ForeignKey("users.fNum", onupdate="CASCADE"), index=True) 
    requested_fnum = Column(String, nullable=True)
    requested_rank = Column(String, nullable=True)
    requested_name = Column(String, nullable=True)
    requested_region = Column(String, nullable=True)
    requested_station = Column(String, nullable=True)
    status = Column(String, default="PENDING") 
    created_at = Column(DateTime, default=get_eat_time)
    reviewed_by = Column(String, nullable=True) 
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class Audit_Logs(Base):
    __tablename__ = "audit_logs"
    __table_args__ = {'extend_existing': True} 
    
    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String)
    target_user = Column(String, nullable=True) 
    status = Column(String, default="SUCCESS") 
    details = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)
    user_fnum = Column(String, ForeignKey("users.fNum", onupdate="CASCADE"), index=True)
    user_name = Column(String, nullable=True)


class Activity_Logs(Base):
    __tablename__ = "activity_logs"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    fnum = Column(String, index=True)
    action = Column(String, nullable=True)
    module = Column(String, nullable=True)
    details = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 9. ADMIN COMMUNICATION
# ==========================================
class Admin_Communication(Base):
    __tablename__ = "Admin_Communication"
    __table_args__ = {'extend_existing': True}
    
    id = Column(Integer, primary_key=True, index=True)
    msg_ref = Column(String, index=True, nullable=True)
    sender_fnum = Column(String, ForeignKey("users.fNum", onupdate="CASCADE"), index=True)
    sender_name = Column(String)
    target_audience = Column(String, index=True)
    target_region = Column(String, index=True, nullable=True)
    target_fnum = Column(JSON, nullable=True) 
    message_type = Column(String)
    subject = Column(String)
    message = Column(Text)
    status = Column(String, default="ACTIVE")
    created_at = Column(DateTime, default=get_eat_time)


class Communication_Reads(Base):
    __tablename__ = "communication_reads"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    comm_id = Column(Integer, ForeignKey("Admin_Communication.id", ondelete="CASCADE"), index=True)
    fnum = Column(String, ForeignKey("users.fNum", onupdate="CASCADE"), index=True)
    read_at = Column(DateTime(timezone=True), server_default=func.now())

# ==========================================
# 10. RECOVERY, CONFIG, ARCHIVE & TEMPLATES
# ==========================================
class Password_Reset_Requests(Base):
    __tablename__ = "password_reset_requests"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    fnum = Column(String, ForeignKey("users.fNum", onupdate="CASCADE"), nullable=False)
    name = Column(String)
    rank = Column(String)
    station = Column(String)
    region = Column(String)
    status = Column(String, default="PENDING") 
    request_date = Column(DateTime, default=get_eat_time)


class PasswordResets(Base):
    __tablename__ = "password_resets"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    fnum = Column(String, index=True, nullable=False)
    token = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)


class SystemConfig(Base):
    __tablename__ = "system_config"
    __table_args__ = {'extend_existing': True}
    
    config_key = Column(String, primary_key=True, index=True)
    config_value = Column(String, nullable=True)


class DocumentArchive(Base):
    __tablename__ = "document_archive"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    file_name = Column(String, nullable=False)
    doc_type = Column(String, nullable=False)
    file_size = Column(String, nullable=True)
    file_path = Column(String, nullable=False)
    region = Column(String, nullable=True)
    station = Column(String, nullable=True)
    uploaded_by = Column(String, nullable=True)
    upload_date = Column(DateTime, default=get_eat_time)


class CommandTemplate(Base):
    __tablename__ = "command_templates"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    file_name = Column(String, nullable=False)
    doc_type = Column(String, nullable=False, default="Command Template")
    file_size = Column(String, nullable=True)
    file_path = Column(String, nullable=False)
    region = Column(String, nullable=True, default="KMP HEADQUARTERS")
    station = Column(String, nullable=True, default="HQ")
    uploaded_by = Column(String, nullable=True)
    upload_date = Column(DateTime, default=get_eat_time)


class LockupMatrix(Base):
    __tablename__ = "lockup_matrix"
    __table_args__ = {'extend_existing': True}

    sn = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sd_ref = Column(String, unique=True, index=True, nullable=False) 
    date = Column(String, index=True, nullable=False)                        
    time = Column(String, nullable=True)                                     
    region = Column(String, index=True, nullable=False)                    
    station = Column(String, index=True, nullable=False)                   
    suspects = Column(Integer, default=0, nullable=False)                  
    
    male_count = Column(Integer, default=0, nullable=False)          
    male_juvenile_count = Column(Integer, default=0, nullable=False)
    female_count = Column(Integer, default=0, nullable=False)         
    female_juvenile_count = Column(Integer, default=0, nullable=False)
    detention_1day = Column(Integer, default=0, nullable=False)     
    detention_2days = Column(Integer, default=0, nullable=False)    
    detention_3days_over = Column(Integer, default=0, nullable=False)

    last_updated_by = Column(String, nullable=True)                  
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class DailySuspectRegister(Base):
    __tablename__ = "daily_suspect_register"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sn = Column(Integer, index=True, nullable=True)

    name = Column(String(180), index=True, nullable=False)
    sex = Column(String(20), default="MALE")
    age = Column(Integer, nullable=True)
    tribe = Column(String(80), nullable=True)
    nationality = Column(String(80), default="UGANDAN")
    residence = Column(String(200), nullable=True)
    contact = Column(String(60), nullable=True)
    next_of_kin = Column(String(200), nullable=True)
    mental_health_status = Column(String(80), default="NORMAL")

    reason_for_detention = Column(Text, nullable=True)
    reference = Column(String(120), index=True, nullable=False)
    sd_ref = Column(String(120), index=True, nullable=True)

    date_in = Column(String(30), index=True, nullable=True)
    date_out = Column(String(30), nullable=True)
    status = Column(String(60), default="IN CUSTODY", index=True)

    region = Column(String(120), index=True, nullable=True)
    station = Column(String(140), index=True, nullable=False)

    entered_by = Column(String(180), nullable=True)
    last_updated_by = Column(String(180), nullable=True)
    created_at = Column(String(40), nullable=True)


class GeneralDocuments(Base):
    __tablename__ = "general_documents"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    file_name = Column(String, nullable=False)
    doc_type = Column(String, nullable=False, default="General Document")
    file_size = Column(String, nullable=True)
    file_path = Column(String, nullable=False)
    region = Column(String, nullable=True, default="KMP HEADQUARTERS")
    station = Column(String, nullable=True, default="HQ")
    uploaded_by = Column(String, nullable=True)
    upload_date = Column(DateTime, default=get_eat_time)

General_Documents = GeneralDocuments

class OperationalDocumentEmbedding(Base):
    __tablename__ = "operational_document_embeddings"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(String(100), nullable=False, index=True)
    document_type = Column(String(50), nullable=False)
    title = Column(String(255))
    chunk_index = Column(Integer, default=0)
    content = Column(Text, nullable=False)
    embedding = Column(Vector(1536))
    region = Column(String(100), index=True)
    division = Column(String(100), index=True)
    station = Column(String(100), index=True)
    sd_ref = Column(String(100), index=True)
    created_at = Column(DateTime)

# ==========================================
# 11. AI COMMAND CONSOLE LOGS
# ==========================================
class AI_Command_Logs(Base):
    __tablename__ = "ai_command_logs"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    fnum = Column(String, index=True)
    prompt = Column(Text, nullable=False)
    response = Column(Text, nullable=True)
    target_region = Column(String, default="ALL REGIONS")
    target_station = Column(String, default="ALL STATIONS")
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 12. COMMAND COMPLIANCE & DEFAULTERS LEDGER
# ==========================================
class Daily_Compliance_Tracker(Base):
    __tablename__ = "daily_compliance_tracker"
    __table_args__ = (
        UniqueConstraint('date', 'station', name='uix_date_station_compliance'),
        {'extend_existing': True}
    )

    id = Column(Integer, primary_key=True, index=True)
    date = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=False)
    station = Column(String, index=True, nullable=False)
    status = Column(String, default="DEFAULTED", nullable=False) 
    timestamp = Column(DateTime, default=get_eat_time)
    resolved_by = Column(String, nullable=True) 

# ==========================================
# 13. TRAFFIC & ACCIDENTS STATISTICS
# ==========================================
class Accidents_Statistics(Base):
    __tablename__ = "accidents_statistics"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True, autoincrement=True)
    date = Column(String, nullable=False)
    region = Column(String, index=True, nullable=False)
    station = Column(String, index=True, nullable=False)
    
    nature_of_accident = Column(String, nullable=False)
    
    minor = Column(Integer, default=0)
    serious = Column(Integer, default=0)
    fatal = Column(Integer, default=0)
    victims = Column(Integer, default=0)
    total = Column(Integer, default=0)
    
    entered_by = Column(String, nullable=True)
    last_updated_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)

# ======================================================================
# 14. FIRES SUMMARY LEDGER
# ======================================================================
class Fire_Statistics(Base):
    __tablename__ = "fire_statistics"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, nullable=True)
    region = Column(String(100), index=True, nullable=False)
    station = Column(String(100), index=True, nullable=False)
    date = Column(String(20), index=True, nullable=False)
    nature_of_fire = Column(String(200), nullable=False)
    status_findings = Column(String(255), default="UNDER INVESTIGATION")
    minor_outbreaks = Column(Integer, default=0)
    major_disasters = Column(Integer, default=0)
    fatal_fires = Column(Integer, default=0)
    victims = Column(Integer, default=0)
    total = Column(Integer, default=0)
    narrative = Column(Text, nullable=True)
    entered_by = Column(String(150), nullable=True)
    last_updated_by = Column(String(150), nullable=True)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 15. AGRICULTURAL CRIME SUMMARY LEDGER
# ==========================================
class Agricultural_Crime_Summary(Base):
    __tablename__ = "agricultural_crime_summary"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True)
    region = Column(String, index=True)
    station = Column(String, index=True)
    date = Column(String, index=True)
    
    agric_crime_report = Column(String, nullable=False) 
    number_count = Column(Integer, default=0)            
    recoveries = Column(Integer, default=0)                
    status = Column(String, default="UNDER INVESTIGATION") 
    
    last_updated_by = Column(String)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 16. IMPOUNDED EXHIBITS
# ==========================================
class Impounded_Exhibits(Base):
    __tablename__ = "impounded_exhibits"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True, autoincrement=True)
    category = Column(String, default="GENERAL PROPERTY")
    reg_no = Column(String, index=True, nullable=False)
    type_make = Column(String, nullable=False)
    colour = Column(String, nullable=False)
    case_no = Column(String, index=True, nullable=False)
    reason = Column(String, nullable=False)
    status = Column(String, default="COURT")
    unit_responsible = Column(String, default="CID")
    assorted_items = Column(String, default="NIL")
    comment = Column(String, default="NIL")
    photo_url = Column(String, nullable=True)
    region = Column(String, index=True, nullable=False)
    station = Column(String, index=True, nullable=False)
    date_impounded = Column(String, nullable=True)
    impounded_by_fnum = Column(String, nullable=True)
    impounded_by_rank = Column(String, nullable=True)
    impounded_by_name = Column(String, nullable=True)
    date_cleared = Column(String, nullable=True)
    entered_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_eat_time)

# ==========================================
# 17. STATION CHARGE OFFICE HANDOVERS & DESK SESSIONS
# ==========================================
class ChargeOfficeHandover(Base):
    __tablename__ = "charge_office_handovers"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sd_ref = Column(String(100), nullable=False, index=True)
    station = Column(String(120), nullable=False, index=True)
    region = Column(String(120), nullable=False, index=True)
    division = Column(String(120), nullable=True)
    date_recorded = Column(String(30), nullable=False)
    time_recorded = Column(String(30), nullable=False)
    shift_label = Column(String(50), nullable=True)  # e.g., DUTY HANDOVER / DUTY TAKEOVER / PROPERTY/ITEM HANDOVER
    handover_narrative = Column(Text, nullable=False)
    created_by_account = Column(String(160), nullable=True)
    desk_label = Column(String(32), nullable=True)
    officer_fnum = Column(String(64), nullable=True)
    officer_rank = Column(String(32), nullable=True)
    officer_name = Column(String(160), nullable=True)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)


class ChargeOfficeDeskSession(Base):
    __tablename__ = "charge_office_desk_sessions"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    jti = Column(String(64), unique=True, index=True, nullable=False)
    account_fnum = Column(String(64), index=True, nullable=False)   # e.g. CO-SEETA
    station = Column(String(120), index=True, nullable=False)       # e.g. SEETA
    region = Column(String(120), index=True, nullable=False)        # e.g. KMP EAST
    desk_number = Column(Integer, nullable=False)                   # 1..5
    desk_label = Column(String(32), nullable=False)                 # DESK 1..DESK 5

    # Independent Desk Officer (Digital Signature Owner)
    desk_officer_fnum = Column(String(64), nullable=True)
    desk_officer_rank = Column(String(32), nullable=True)
    desk_officer_name = Column(String(160), nullable=True)
    desk_officer_phone = Column(String(32), nullable=True)

    # Subdivided Shift Command & SD Constable Particulars
    oc_fnum = Column(String(64), nullable=True)
    oc_rank = Column(String(32), nullable=True)
    oc_name = Column(String(160), nullable=True)
    duty_officer_fnum = Column(String(64), nullable=True)
    duty_officer_rank = Column(String(32), nullable=True)
    duty_officer_name = Column(String(160), nullable=True)
    duty_cadence = Column(String(32), nullable=True)
    sd_constable_1_fnum = Column(String(64), nullable=True)
    sd_constable_1_rank = Column(String(32), nullable=True)
    sd_constable_1_name = Column(String(160), nullable=True)
    sd_constable_2_fnum = Column(String(64), nullable=True)
    sd_constable_2_rank = Column(String(32), nullable=True)
    sd_constable_2_name = Column(String(160), nullable=True)

    # Shift Command & Support Roster (JSON strings)
    oc_station_json = Column(Text, nullable=True)
    duty_officer_json = Column(Text, nullable=True)
    sd_constable_json = Column(Text, nullable=True)
    additional_personnel_json = Column(Text, nullable=True)

    # Gateway 1 & Gateway 2 Verification State
    otp_code = Column(String(12), nullable=True)
    otp_expires_at = Column(DateTime, nullable=True)
    is_verified = Column(Boolean, default=False, nullable=False)
    verified_at = Column(DateTime, nullable=True)

    # 12-Hour Shift Lock Lifecycle
    active = Column(Boolean, default=True, index=True, nullable=False)
    shift_started_at = Column(DateTime, default=get_eat_time, nullable=False)
    shift_expires_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, default=get_eat_time, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    ended_reason = Column(String(64), nullable=True)


class ChargeOfficeShiftState(Base):
    __tablename__ = "charge_office_shift_states"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    station_key = Column(String(180), unique=True, index=True, nullable=False)
    station = Column(String(120), nullable=False)
    region = Column(String(120), nullable=False)

    # Subdivided Shift Command & SD Constable Particulars
    oc_fnum = Column(String(64), nullable=True)
    oc_rank = Column(String(32), nullable=True)
    oc_name = Column(String(160), nullable=True)
    duty_officer_fnum = Column(String(64), nullable=True)
    duty_officer_rank = Column(String(32), nullable=True)
    duty_officer_name = Column(String(160), nullable=True)
    duty_cadence = Column(String(32), nullable=True)
    orderly_sgt_fnum = Column(String(64), nullable=True)
    orderly_sgt_rank = Column(String(32), nullable=True)
    orderly_sgt_name = Column(String(160), nullable=True)
    sd_constable_1_fnum = Column(String(64), nullable=True)
    sd_constable_1_rank = Column(String(32), nullable=True)
    sd_constable_1_name = Column(String(160), nullable=True)
    sd_constable_2_fnum = Column(String(64), nullable=True)
    sd_constable_2_rank = Column(String(32), nullable=True)
    sd_constable_2_name = Column(String(160), nullable=True)

    duty_officer_json = Column(Text, nullable=True)
    sd_constable_json = Column(Text, nullable=True)
    additional_personnel_json = Column(Text, nullable=True)
    desk_officers_json = Column(Text, nullable=True)  # {"1": {...}, ..., "5": {...}}
    updated_at = Column(DateTime, default=get_eat_time, nullable=False)

# ==========================================
# 18. 999 EMERGENCY RESPONSE UNIT (ERU)
# ==========================================
class Eru999Incident(Base):
    __tablename__ = "eru_999_incidents"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)
    sn = Column(Integer, index=True, nullable=True)
    date = Column(String(20), index=True, nullable=False)
    time_of_reporting = Column(String(20), nullable=False)
    eru_ref = Column(String(100), index=True, nullable=False)
    category = Column(String(100), index=True, nullable=False, default="CRIMINAL ACTIVITY")
    incident = Column(String(255), nullable=False)
    place_location = Column(String(255), nullable=False)
    response_time = Column(String(20), nullable=False)
    response_minutes = Column(Integer, nullable=True)
    action_taken = Column(Text, nullable=False)
    responsible_officer = Column(String(255), nullable=False)

    region = Column(String(120), index=True, nullable=True)
    unit = Column(String(120), index=True, nullable=True)
    patrol_vehicle = Column(String(100), nullable=True)
    recorded_by = Column(String(160), nullable=True)
    entered_by = Column(String(255), nullable=True)
    last_updated_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)
    updated_at = Column(DateTime, nullable=True)


Eru999Incidents = Eru999Incident
eru_999_incidents = Eru999Incident


# =====================================================================
# CROSS-ROUTER COMPATIBILITY ALIASES (COMPREHENSIVE)
# =====================================================================
CrimeReports = Crime_Reports
SuspectLockup = Suspect_Lockup

OperationalStatistics = Operational_Statistics
OperationalStats = Operational_Statistics
operational_statistics = Operational_Statistics
Stats = Operational_Statistics

Agric_Crimes_Statistics = AgricCrimeStatistics
AgricCrimesStatistics = AgricCrimeStatistics
Agric_Crime_Statistics = AgricCrimeStatistics
AgricStats = AgricCrimeStatistics
Agric_Stats = AgricCrimeStatistics
agric_crimes_statistics = AgricCrimeStatistics

SuccessStories = Success_Stories
Nominal_Roll = NominalRoll
Nominal_Roll_Archives = NominalRollArchive
NominalRollArchives = NominalRollArchive
Archived_Personnel = NominalRollArchive

AuditLogs = Audit_Logs
ActivityLogs = Activity_Logs
ModificationRequests = Modification_Requests
PasswordResetRequests = Password_Reset_Requests
CommunicationReads = Communication_Reads
AdminCommunication = Admin_Communication
AICommandLogs = AI_Command_Logs
AI_Logs = AI_Command_Logs
AILogs = AI_Command_Logs

Lockup_Matrix = LockupMatrix
Daily_Suspect_Register = DailySuspectRegister
suspect_register = DailySuspectRegister
DailyComplianceTracker = Daily_Compliance_Tracker

AccidentsStatistics = Accidents_Statistics
accidents_statistics = Accidents_Statistics

FireStatistics = Fire_Statistics
FiresStats = Fire_Statistics
fire_statistics = Fire_Statistics

AgriculturalCrimeSummary = Agricultural_Crime_Summary
agricultural_crime_summary = Agricultural_Crime_Summary

ImpoundedExhibits = Impounded_Exhibits
Exhibits = Impounded_Exhibits

CaseStatements = Case_Statements
case_statements = Case_Statements

ChargeOfficeHandovers = ChargeOfficeHandover
charge_office_handovers = ChargeOfficeHandover
ChargeOfficeShiftHandover = ChargeOfficeHandover
ChargeOfficeDeskSessions = ChargeOfficeDeskSession
ChargeOfficeShiftStates = ChargeOfficeShiftState

class PrisonerPropertyAPP(Base):
    __tablename__ = "prisoner_property_app"
    __table_args__ = {'extend_existing': True}

    id = Column(Integer, primary_key=True, index=True)  # Serves as SN
    report_id = Column(Integer, index=True, nullable=True)
    suspect_id = Column(Integer, index=True, nullable=True)
    sd_ref = Column(String, index=True, nullable=False)
    region = Column(String, index=True, nullable=True)
    station = Column(String, index=True, nullable=True)

    suspect_name = Column(String, nullable=False)
    sex = Column(String, nullable=True)
    age = Column(Integer, nullable=True)
    residence = Column(String, nullable=True)
    nationality = Column(String, nullable=True)

    property_tags = Column(Text, nullable=True)       # JSON array: ["CASH", "SMARTPHONE", "SHOES", ...]
    property_details = Column(Text, nullable=False)   # Exact models, amounts, colours, serials

    suspect_sign = Column(String, nullable=True)      # Prisoner sign / thumbprint confirmation
    officer_sign = Column(String, nullable=True)      # Receiving officer signature
    release_sign = Column(String, nullable=True)      # Sign-out acknowledgement when returned
    release_status = Column(String, default="IN CUSTODY")  # IN CUSTODY | RETURNED | HANDED TO NEXT OF KIN

    entered_by = Column(String, nullable=True)
    created_at = Column(String, nullable=True)        # EAT Date & Time (YYYY-MM-DD HH:MM:SS EAT)

# ==========================================
# 19. INTER-AGENCY INTEROPERABILITY (CRMS / CID / ODPP / ECCMIS)
# ==========================================
class InteropCaseLink(Base):
    """
    Immutable cross-agency correlation mapping linking one KMP Station Diary
    reference (kmp_sd_ref) across CRMS, CID, ODPP/PROCAMIS, and Judiciary/ECCMIS.
    """

    __tablename__ = "interop_case_links"
    __table_args__ = (
        UniqueConstraint("kmp_sd_ref", "station_code", name="uq_interop_sd_station"),
        Index("ix_interop_cid_crb", "cid_crb_no"),
        Index("ix_interop_procamis_id", "procamis_case_id"),
        Index("ix_interop_eccmis_no", "eccmis_file_no"),
        Index("ix_interop_stage", "current_stage"),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)

    # Cross-agency correlation keys
    kmp_sd_ref = Column(String(64), nullable=False, index=True)
    station_code = Column(String(40), nullable=False, index=True)
    region = Column(String(40), nullable=True)
    station_name = Column(String(80), nullable=True)

    crms_ref = Column(String(64), nullable=True)
    cid_crb_no = Column(String(64), nullable=True)
    procamis_case_id = Column(String(80), nullable=True)
    eccmis_file_no = Column(String(80), nullable=True)

    # Minimal workflow metadata
    offence_category = Column(String(120), nullable=False)
    current_stage = Column(String(64), nullable=False, default="STATION_REGISTERED")
    # Stages: STATION_REGISTERED, SYNCED_TO_CRMS, HANDED_TO_CID,
    #         SUBMITTED_TO_ODPP_FOR_SANCTION, RETURNED_BY_ODPP,
    #         FILED_IN_ECCMIS, COURT_HEARING_SCHEDULED, DISPOSED,
    #         FALLBACK_ENCRYPTED_EXPORT

    delivery_channel = Column(String(40), nullable=False, default="PENDING")
    # Channels: INTERNAL_API, UGHUB_VPN, FALLBACK_AES256_DOSSIER, MANUAL_REF

    # 48-hour constitutional detention monitoring snapshot
    suspects_in_custody = Column(Integer, nullable=False, default=0)
    hours_since_arrest = Column(Integer, nullable=True)
    overstay_warning = Column(Boolean, nullable=False, default=False)
    exhibit_count = Column(Integer, nullable=False, default=0)
    cctv_clip_ref = Column(String(80), nullable=True)
    eru_999_ref = Column(String(64), nullable=True)

    # Read-only Judiciary / ODPP status feedback mirrored to station
    court_name = Column(String(120), nullable=True)
    next_hearing_date = Column(DateTime, nullable=True)
    custody_outcome = Column(String(64), nullable=True)  # e.g., REMANDED, BAILED, DISCHARGED
    exhibit_disposal_order = Column(String(160), nullable=True)
    odpp_feedback_note = Column(String(500), nullable=True)

    # Integrity & audit timestamps
    last_payload_sha256 = Column(String(64), nullable=True)
    created_by_fnum = Column(String(40), nullable=False)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)
    updated_at = Column(DateTime, default=get_eat_time, onupdate=get_eat_time, nullable=False)

    transactions = relationship(
        "InteropTransactionLog",
        back_populates="case_link",
        cascade="all, delete-orphan",
    )


class InteropTransactionLog(Base):
    """
    Append-only audit log of every outbound dispatch and inbound callback.
    Enforces idempotency via unique idempotency_key to prevent duplicate filings.
    """

    __tablename__ = "interop_transaction_logs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_interop_idempotency_key"),
        Index("ix_interop_tx_target_status", "target_system", "status"),
        Index("ix_interop_tx_created", "created_at"),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    case_link_id = Column(
        Integer,
        ForeignKey("interop_case_links.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    direction = Column(String(16), nullable=False)  # OUTBOUND | INBOUND
    source_system = Column(String(40), nullable=False, default="KMP-CSDMS")
    target_system = Column(String(40), nullable=False)  # CRMS | CID | ODPP_PROCAMIS | JUDICIARY_ECCMIS | CCTV_999
    endpoint_path = Column(String(160), nullable=False)
    idempotency_key = Column(String(120), nullable=False)

    payload_sha256 = Column(String(64), nullable=False)
    payload_metadata = Column(JSONB, nullable=True)  # Minimized metadata only (no sensitive PII dumps)

    status = Column(String(32), nullable=False, default="QUEUED_STUB")
    # Status: QUEUED_STUB, SENT, ACKNOWLEDGED, FALLBACK_EXPORT, REJECTED, ERROR
    http_status_code = Column(Integer, nullable=True)
    external_reference = Column(String(100), nullable=True)
    error_detail = Column(Text, nullable=True)

    actor_fnum = Column(String(40), nullable=False)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)

    case_link = relationship("InteropCaseLink", back_populates="transactions")

# ==========================================
# 20. COLD ARCHIVE MANIFESTS (5-YEAR S3 RETRIEVAL INDEX)
# ==========================================
class ArchiveManifest(Base):
    __tablename__ = "archive_manifests"
    __table_args__ = (
        Index("idx_archive_manifests_module_period", "module", "period_start", "period_end"),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    archive_id = Column(String(64), unique=True, index=True, nullable=False)
    module = Column(String(64), index=True, nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    region_scope = Column(String(120), nullable=False, default="ALL")
    record_count = Column(Integer, nullable=False, default=0)
    raw_bytes = Column(Integer, nullable=False, default=0)
    compressed_bytes = Column(Integer, nullable=False, default=0)
    s3_bucket = Column(String(128), nullable=False)
    s3_key = Column(Text, nullable=False)
    schema_version = Column(String(32), nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    seal_hmac = Column(String(64), nullable=False)
    created_by_fnum = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, default="SEALED")
    created_at = Column(DateTime, default=get_eat_time, nullable=False)

class ExportForensicLedger(Base):
    __tablename__ = "export_forensic_ledger"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True)
    outer_sha256 = Column(String(64), index=True, nullable=True)   # SHA-256 of .zip (if zipped)
    inner_sha256 = Column(String(64), index=True, nullable=False)  # SHA-256 of raw document
    archive_filename = Column(String(255), nullable=True)
    inner_filename = Column(String(255), nullable=False)
    exporter_fnum = Column(String(64), index=True, nullable=False)
    exporter_rank = Column(String(64), nullable=True)
    exporter_name = Column(String(160), nullable=True)
    exporter_station = Column(String(120), nullable=True)
    exporter_region = Column(String(120), nullable=True)
    export_module = Column(String(80), nullable=False)             # e.g. CASE_STATEMENTS
    export_path = Column(String(255), nullable=False)              # e.g. /api/v1/statements/59/export
    seal_hmac = Column(String(64), nullable=False)
    exported_at = Column(DateTime, default=get_eat_time, nullable=False)

# ==========================================
# 21. EVENTS MANAGEMENT & CANINE OPERATIONS
# ==========================================
class EventManagement(Base):
    __tablename__ = "events_management"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sn = Column(Integer, unique=True, index=True, nullable=True)

    date_created = Column(Date, server_default=func.current_date(), nullable=False)
    time_created = Column(String(20), nullable=False)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)

    clearance_request_no = Column(String(100), unique=True, index=True, nullable=False)
    nature_of_event = Column(String(120), nullable=False, index=True)
    nature_of_event_custom = Column(String(200), nullable=True)

    planned_date = Column(Date, nullable=False, index=True)
    agreed_date = Column(Date, nullable=True, index=True)

    region = Column(String(100), nullable=False, index=True)
    station = Column(String(120), nullable=False, index=True)
    exact_address = Column(Text, nullable=False)

    organiser_name = Column(String(150), nullable=True)
    organiser_phone = Column(String(40), nullable=True)
    organiser_email = Column(String(160), nullable=True)

    # Stage 2: URA Revenue / Terms Confirmation
    ura_receipt_no = Column(String(120), nullable=True)
    ura_confirmed_at = Column(DateTime, nullable=True)

    # Stage 3 & 4: Clearance Status & Auto-Generated Authorisation Number
    request_status = Column(String(40), default="PENDING_ACTION", nullable=False, index=True)
    decision_notes = Column(Text, nullable=True)
    event_auth_no = Column(String(64), unique=True, index=True, nullable=True)
    cleared_at = Column(DateTime, nullable=True)

    # Tier-Gated Ground Command Cascade
    kmp_commander_remarks = Column(Text, nullable=True)
    kmp_commander_signed_by = Column(String(160), nullable=True)
    kmp_commander_at = Column(DateTime, nullable=True)

    rpc_remarks = Column(Text, nullable=True)
    rpc_signed_by = Column(String(160), nullable=True)
    rpc_at = Column(DateTime, nullable=True)

    dpc_acknowledgment = Column(Text, nullable=True)
    dpc_signed_by = Column(String(160), nullable=True)
    dpc_at = Column(DateTime, nullable=True)

    # Post-Event AOR Commander Remarks
    commander_status = Column(String(60), default="PENDING_COMMANDER_REMARKS", nullable=False, index=True)
    incident_details = Column(Text, nullable=True)
    improvement_suggestions = Column(Text, nullable=True)
    postpone_cancel_reason = Column(Text, nullable=True)
    commander_remarks_by = Column(String(150), nullable=True)
    commander_remarks_at = Column(DateTime, nullable=True)

    created_by_fnum = Column(String(64), nullable=False, index=True)
    created_by_name = Column(String(150), nullable=True)
    notification_sent = Column(Boolean, default=False, nullable=False)

class CanineOperation(Base):
    __tablename__ = "canine_operations"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sn = Column(Integer, unique=True, index=True, nullable=True)

    date_created = Column(Date, server_default=func.current_date(), nullable=False)
    time_created = Column(String(20), nullable=False)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)

    f_num = Column(String(64), nullable=False, index=True)
    rank = Column(String(64), nullable=False)
    handler_name = Column(String(150), nullable=False)
    dog_name = Column(String(100), nullable=False, index=True)

    region = Column(String(100), nullable=True, index=True)
    station = Column(String(120), nullable=True, index=True)

    nature_of_incident = Column(String(120), nullable=False, index=True)
    nature_of_incident_custom = Column(String(200), nullable=True)
    incident_reference = Column(String(120), nullable=True, index=True)

    book_out_ref = Column(String(120), nullable=False)
    book_back_ref = Column(String(120), nullable=True)
    book_back_time = Column(String(20), nullable=True)
    deployment_outcome = Column(String(60), default="DISPATCHED", nullable=False, index=True)

    handler_remarks = Column(Text, nullable=True)
    logged_by_fnum = Column(String(64), nullable=False, index=True)

# ==========================================
# 22. DISCIPLINARY RECORDS (NOMINAL ROLL SUB-MODULE)
# ==========================================
class DisciplinaryRecord(Base):
    __tablename__ = "disciplinary_records"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    sn = Column(Integer, index=True, nullable=True)

    # Immutable append-only versioning chain (original v1 is never overwritten)
    root_record_id = Column(Integer, index=True, nullable=True)
    parent_record_id = Column(Integer, nullable=True)
    version_no = Column(Integer, default=1, nullable=False)
    entry_mode = Column(String(20), default="NEW", nullable=False)  # NEW | UPDATE
    is_latest = Column(Boolean, default=True, nullable=False)

    # Officer & Jurisdiction particulars
    f_num = Column(String(64), index=True, nullable=False)
    rank = Column(String(64), nullable=False)
    name = Column(String(180), index=True, nullable=False)
    region = Column(String(120), index=True, nullable=False)
    station = Column(String(140), index=True, nullable=False)
    unit = Column(String(160), index=True, nullable=False)

    # Disciplinary references & charge details
    dor = Column(String(120), index=True, nullable=True)
    dcr = Column(String(120), index=True, nullable=True)
    crb = Column(String(120), index=True, nullable=True)
    offence = Column(Text, nullable=False)
    date_charged = Column(Date, index=True, nullable=False)
    status_decision = Column(String(160), index=True, nullable=False)
    remarks = Column(Text, nullable=True)

    # System audit & tracking columns (EAT)
    entered_by = Column(String(180), nullable=False)
    entered_by_fnum = Column(String(64), index=True, nullable=False)
    date_recorded = Column(Date, index=True, nullable=False)
    time_recorded = Column(String(32), nullable=False)
    created_at = Column(DateTime, default=get_eat_time, nullable=False)


Disciplinary_Records = DisciplinaryRecord
DisciplinaryRecords = DisciplinaryRecord
disciplinary_records = DisciplinaryRecord
