from functools import lru_cache
from urllib.parse import quote_plus
from sqlalchemy import BigInteger, Boolean, CHAR, CheckConstraint, Column, DECIMAL, ForeignKey, Integer, SmallInteger, String, UniqueConstraint, create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.dialects.mysql import DOUBLE, TINYINT

Base = declarative_base()


class Site(Base):
    __tablename__ = 'sites'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)


class Group(Base):
    __tablename__ = 'meter_groups'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)


class ChipSupplier(Base):
    __tablename__ = 'chip_suppliers'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)


class User(Base):
    __tablename__ = 'users'
    __table_args__ = (
        CheckConstraint("role IN ('USER', 'ADMIN')", name='ck_users_role'),
    )

    id = Column(String(50), primary_key=True)
    displayName = Column(String(100), nullable=False)
    role = Column(String(10), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    pinHash = Column(String(255), nullable=True)
    sessionVersion = Column(Integer, nullable=False, default=0)
    failedAttempts = Column(Integer, nullable=False, default=0)
    lockedUntil = Column(BigInteger, nullable=False, default=0)


class ChipDelivery(Base):
    __tablename__ = 'chip_deliveries'
    __table_args__ = (
        CheckConstraint('sampleSet BETWEEN 1 AND 4', name='ck_chip_deliveries_sample_set'),
        CheckConstraint("status IN ('FINISHED', 'DELETED')", name='ck_chip_deliveries_status'),
    )

    id = Column(Integer, primary_key=True)
    OID = Column(CHAR(36), nullable=False, unique=True)
    number = Column(String(20), nullable=False)
    supplierId = Column(Integer, ForeignKey('chip_suppliers.id'), nullable=False)
    plate = Column(String(12), nullable=False)
    netKg = Column(DECIMAL(10, 1), nullable=False)
    sampleSet = Column(SmallInteger().with_variant(TINYINT(), 'mysql'), nullable=False)
    wet1G = Column(DECIMAL(8, 1), nullable=False)
    wet2G = Column(DECIMAL(8, 1), nullable=False)
    wet3G = Column(DECIMAL(8, 1), nullable=False)
    dry1G = Column(DECIMAL(8, 1), nullable=False)
    dry2G = Column(DECIMAL(8, 1), nullable=False)
    dry3G = Column(DECIMAL(8, 1), nullable=False)
    tare1G = Column(DECIMAL(8, 1), nullable=False)
    tare2G = Column(DECIMAL(8, 1), nullable=False)
    tare3G = Column(DECIMAL(8, 1), nullable=False)
    moisture1 = Column(DECIMAL(5, 2), nullable=False)
    moisture2 = Column(DECIMAL(5, 2), nullable=False)
    moisture3 = Column(DECIMAL(5, 2), nullable=False)
    moistureAvg = Column(DECIMAL(5, 2), nullable=False)
    dryingStartedMs = Column(BigInteger, nullable=False)
    driedMs = Column(BigInteger, nullable=False)
    status = Column(String(20), nullable=False)
    createdBy = Column(String(50), nullable=False)
    sampledBy = Column(String(50), nullable=False)
    driedBy = Column(String(50), nullable=False)
    updatedBy = Column(String(50), nullable=False)
    sentBy = Column(String(50), nullable=False)
    deletedBy = Column(String(50), nullable=True)
    deletedMs = Column(BigInteger, nullable=True)
    updatedMs = Column(BigInteger, nullable=False)


class ChipWeighing(Base):
    __tablename__ = 'chip_weighings'
    __table_args__ = (UniqueConstraint('deliveryId', 'weighingId', name='uq_chip_weighings_delivery_weighing'),)

    id = Column(Integer, primary_key=True)
    deliveryId = Column(Integer, ForeignKey('chip_deliveries.id', ondelete='CASCADE'), nullable=False)
    weighingId = Column(String(50), nullable=False)
    arrivedMs = Column(BigInteger, nullable=False)
    grossKg = Column(DECIMAL(10, 1), nullable=False)
    tareKg = Column(DECIMAL(10, 1), nullable=False)
    netKg = Column(DECIMAL(10, 1), nullable=False)


class InspectionPoint(Base):
    __tablename__ = 'inspection_points'

    id = Column(String(30), primary_key=True)
    area = Column(String(30), nullable=False)
    component = Column(String(60), nullable=True)
    text = Column(String(200), nullable=False)
    sortOrder = Column(Integer, nullable=False)
    active = Column(Boolean, nullable=False)


class Inspection(Base):
    __tablename__ = 'inspections'
    __table_args__ = (
        CheckConstraint("status IN ('FINISHED', 'DELETED')", name='ck_inspections_status'),
    )

    id = Column(Integer, primary_key=True)
    OID = Column(CHAR(36), nullable=False, unique=True)
    performedBy = Column(String(50), nullable=False)
    startedMs = Column(BigInteger, nullable=False)
    finishedMs = Column(BigInteger, nullable=False)
    okCount = Column(SmallInteger, nullable=False)
    failCount = Column(SmallInteger, nullable=False)
    status = Column(String(20), nullable=False)
    updatedBy = Column(String(50), nullable=True)
    updatedMs = Column(BigInteger, nullable=False)
    sentBy = Column(String(50), nullable=False)
    deletedBy = Column(String(50), nullable=True)
    deletedMs = Column(BigInteger, nullable=True)


class InspectionItem(Base):
    __tablename__ = 'inspection_items'
    __table_args__ = (
        UniqueConstraint('inspectionOID', 'pointId', name='uq_inspection_items_inspection_point'),
        CheckConstraint('ok IN (0, 1)', name='ck_inspection_items_ok'),
        CheckConstraint('ok = 0 OR comment IS NULL', name='ck_inspection_items_comment'),
    )

    id = Column(Integer, primary_key=True)
    inspectionOID = Column(CHAR(36), ForeignKey('inspections.OID'), nullable=False)
    pointId = Column(String(30), ForeignKey('inspection_points.id'), nullable=False)
    pointText = Column(String(250), nullable=False)
    ok = Column(Boolean, nullable=False)
    comment = Column(String(500), nullable=True)
    answeredMs = Column(BigInteger, nullable=False)


class SubGroup(Base):
    __tablename__ = 'subgroups'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)


class Unit(Base):
    __tablename__ = 'units'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)


class MeterName(Base):
    __tablename__ = 'meter_names'

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)


class Meter(Base):
    __tablename__ = 'meters'

    id = Column(Integer, primary_key=True)
    code = Column(String(255), nullable=False, unique=True)
    reportCode = Column(String(255), nullable=True)
    siteId = Column(Integer, ForeignKey('sites.id'), nullable=False)
    groupId = Column(Integer, ForeignKey('meter_groups.id'), nullable=False)
    subGroupId = Column(Integer, ForeignKey('subgroups.id'), nullable=False)
    unitId = Column(Integer, ForeignKey('units.id'), nullable=False)
    meterNameId = Column(Integer, ForeignKey('meter_names.id'), nullable=False)
    name = Column(String(255), nullable=False)
    decimals = Column(Integer, nullable=False)
    cumulative = Column(Boolean, nullable=True)


@lru_cache(maxsize=32)
def get_engine(host, user, password, database):
    """Return a cached SQLAlchemy engine for a given database configuration."""
    url = f'mysql+mysqlconnector://{quote_plus(user)}:{quote_plus(password)}@{host}/{database}'
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=10,
    )


@lru_cache(maxsize=32)
def get_session_factory(host, user, password, database):
    """Return a cached session factory using a shared engine for the database."""
    engine = get_engine(host, user, password, database)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_session(host, user, password, database):
    """Create a request-scoped database session from the shared factory."""
    return get_session_factory(host, user, password, database)()

class Measures(Base):
    __tablename__ = 'measures'

    id = Column(Integer, primary_key=True)
    OID = Column(String(255), nullable=False, unique=True)
    siteId = Column(Integer, ForeignKey('sites.id'), nullable=False)
    groupId = Column(Integer, ForeignKey('meter_groups.id'), nullable=False)
    subGroupId = Column(Integer, ForeignKey('subgroups.id'), nullable=False)
    unitId = Column(Integer, ForeignKey('units.id'), nullable=False)
    meterNameId = Column(Integer, ForeignKey('meter_names.id'), nullable=False)
    value = Column(DOUBLE, nullable=False)
    timestampMs = Column(BigInteger, nullable=False)
    enteredBy = Column(String(255), nullable=False)

    def __repr__(self):
        return f"<Measures(id={self.id}, OID='{self.OID}', siteId={self.siteId}, groupId={self.groupId}, subGroupId={self.subGroupId}, unitId={self.unitId}, meterNameId={self.meterNameId}, value={self.value}, timestampMs={self.timestampMs}, enteredBy='{self.enteredBy}')>"