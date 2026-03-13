import hashlib
import json
import os
from datetime import datetime

class SchemaBlockchain:
    def __init__(self, gen=False):
        self.db_file = "schemaBlockchainDatabase.json"
        if gen or not os.path.exists(self.db_file):
            self.blocks = []
            self._save_blockchain()
        else:
            self._load_blockchain()
        
        self.__secret = ''
        self.__difficulty = 4
        
        # Generate secret hash
        i = 0
        while True:
            _hash = hashlib.sha256(str(i).encode('utf-8')).hexdigest()
            if _hash[:self.__difficulty] == '0' * self.__difficulty:
                self.__secret = _hash
                break
            i += 1
    
    def _load_blockchain(self):
        """Load blockchain from JSON file"""
        try:
            with open(self.db_file, 'r') as f:
                self.blocks = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.blocks = []
    
    def _save_blockchain(self):
        """Save blockchain to JSON file"""
        with open(self.db_file, 'w') as f:
            json.dump(self.blocks, f, indent=4)
    
    def create_block(self, schema_id, schema_name, schema_type, required_fields, 
                     description="", created_by="government", version="1.0", 
                     is_active=True, allowed_values=None):
        """
        Create a new schema block
        
        Args:
            schema_id: Unique identifier for the schema
            schema_name: Human-readable name
            schema_type: Type of schema (vaccination, test_result, medical_report, general)
            required_fields: List of required field definitions
            description: Schema description
            created_by: Who created the schema
            version: Schema version
            is_active: Whether schema is currently active
            allowed_values: Dict of allowed values for specific fields (e.g., test_names, report_types)
        """
        block = {
            'index': len(self.blocks),
            'schema_id': schema_id,
            'schema_name': schema_name,
            'schema_type': schema_type,
            'required_fields': required_fields,
            'allowed_values': allowed_values or {},
            'description': description,
            'created_by': created_by,
            'version': version,
            'is_active': is_active,
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'action': 'CREATE'
        }
        
        # Set previous hash
        if block['index'] == 0:
            block['previous_hash'] = self.__secret
        else:
            block['previous_hash'] = self.blocks[-1]['hash']
        
        # Mine the block
        i = 0
        while True:
            block['nonce'] = i
            _hash = hashlib.sha256(str(block).encode('utf-8')).hexdigest()
            if _hash[:self.__difficulty] == '0' * self.__difficulty:
                block['hash'] = _hash
                break
            i += 1
        
        self.blocks.append(block)
        self._save_blockchain()
        return block
    
    def update_schema(self, schema_id, schema_name=None, required_fields=None,
                      description=None, version=None, is_active=None, 
                      updated_by="government", allowed_values=None):
        """Update an existing schema by creating a new block"""
        current_schema = self.get_schema_by_id(schema_id)
        if not current_schema:
            return None
        
        block = {
            'index': len(self.blocks),
            'schema_id': schema_id,
            'schema_name': schema_name if schema_name else current_schema['schema_name'],
            'schema_type': current_schema['schema_type'],
            'required_fields': required_fields if required_fields else current_schema['required_fields'],
            'allowed_values': allowed_values if allowed_values is not None else current_schema.get('allowed_values', {}),
            'description': description if description else current_schema['description'],
            'created_by': current_schema['created_by'],
            'updated_by': updated_by,
            'version': version if version else self._increment_version(current_schema['version']),
            'is_active': is_active if is_active is not None else current_schema['is_active'],
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'action': 'UPDATE',
            'previous_version_index': current_schema['index']
        }
        
        block['previous_hash'] = self.blocks[-1]['hash']
        
        # Mine the block
        i = 0
        while True:
            block['nonce'] = i
            _hash = hashlib.sha256(str(block).encode('utf-8')).hexdigest()
            if _hash[:self.__difficulty] == '0' * self.__difficulty:
                block['hash'] = _hash
                break
            i += 1
        
        self.blocks.append(block)
        self._save_blockchain()
        return block
    
    def _increment_version(self, version):
        """Increment version number"""
        try:
            parts = version.split('.')
            parts[-1] = str(int(parts[-1]) + 1)
            return '.'.join(parts)
        except:
            return "1.1"
    
    def validate_blockchain(self):
        """Validate the entire blockchain"""
        if len(self.blocks) == 0:
            return True
        
        for i in range(len(self.blocks) - 1):
            if self.blocks[i]['hash'] != self.blocks[i + 1]['previous_hash']:
                return False
        return True
    
    def get_all_blocks(self):
        """Get all blocks in the blockchain"""
        return self.blocks
    
    def get_schema_by_id(self, schema_id):
        """Get the latest version of a schema by its ID"""
        matching_blocks = [b for b in self.blocks if b['schema_id'] == schema_id]
        if matching_blocks:
            return matching_blocks[-1]
        return None
    
    def get_active_schemas(self):
        """Get all active schemas (latest version of each)"""
        schema_dict = {}
        for block in self.blocks:
            schema_dict[block['schema_id']] = block
        
        active_schemas = [s for s in schema_dict.values() if s.get('is_active', True)]
        return active_schemas
    
    def get_schemas_by_type(self, schema_type):
        """Get all schemas of a specific type"""
        schema_dict = {}
        for block in self.blocks:
            if block['schema_type'] == schema_type:
                schema_dict[block['schema_id']] = block
        
        return [s for s in schema_dict.values() if s.get('is_active', True)]
    
    def get_schema_history(self, schema_id):
        """Get all versions of a schema"""
        return [b for b in self.blocks if b['schema_id'] == schema_id]
    
    def deactivate_schema(self, schema_id, deactivated_by="government"):
        """Deactivate a schema"""
        return self.update_schema(schema_id, is_active=False, updated_by=deactivated_by)
    
    def activate_schema(self, schema_id, activated_by="government"):
        """Activate a schema"""
        return self.update_schema(schema_id, is_active=True, updated_by=activated_by)
    
    def get_allowed_values(self, schema_type, field_name):
        """Get allowed values for a specific field from the latest active schema"""
        schemas = self.get_schemas_by_type(schema_type)
        if schemas:
            latest_schema = schemas[-1]
            allowed_values = latest_schema.get('allowed_values', {})
            return allowed_values.get(field_name, [])
        return []


# Default allowed values
DEFAULT_TEST_NAMES = [
    "Complete Blood Count (CBC)",
    "Blood Sugar (Fasting)",
    "Blood Sugar (PP)",
    "Blood Sugar (Random)",
    "HbA1c",
    "Lipid Profile",
    "Liver Function Test (LFT)",
    "Kidney Function Test (KFT)",
    "Thyroid Profile (T3, T4, TSH)",
    "Urine Analysis",
    "Urine Culture",
    "Stool Analysis",
    "COVID-19 RT-PCR",
    "COVID-19 Rapid Antigen",
    "Dengue NS1",
    "Dengue IgG/IgM",
    "Malaria Test",
    "Typhoid Test (Widal)",
    "HIV Test",
    "Hepatitis B Surface Antigen",
    "Hepatitis C Antibody",
    "Vitamin D",
    "Vitamin B12",
    "Iron Studies",
    "Calcium",
    "Electrolytes",
    "Creatinine",
    "Uric Acid",
    "ESR",
    "CRP (C-Reactive Protein)",
    "Procalcitonin",
    "D-Dimer",
    "Troponin I",
    "BNP/NT-proBNP",
    "Amylase",
    "Lipase",
    "PSA (Prostate Specific Antigen)",
    "CEA (Carcinoembryonic Antigen)",
    "AFP (Alpha-Fetoprotein)",
    "Blood Group & Rh Factor",
    "Cross Match",
    "Coagulation Profile (PT/INR, APTT)",
    "Semen Analysis",
    "Pregnancy Test (Beta hCG)"
]

DEFAULT_REPORT_TYPES = [
    "X-Ray Chest",
    "X-Ray Spine",
    "X-Ray Limbs",
    "X-Ray Abdomen",
    "X-Ray Skull",
    "CT Scan - Head",
    "CT Scan - Chest",
    "CT Scan - Abdomen",
    "CT Scan - Spine",
    "CT Scan - Whole Body",
    "MRI - Brain",
    "MRI - Spine",
    "MRI - Knee",
    "MRI - Shoulder",
    "MRI - Abdomen",
    "MRI - Whole Body",
    "Ultrasound - Abdomen",
    "Ultrasound - Pelvis",
    "Ultrasound - Obstetric",
    "Ultrasound - Thyroid",
    "Ultrasound - Breast",
    "Ultrasound - Doppler",
    "ECG/EKG",
    "2D Echo",
    "Stress Test (TMT)",
    "Holter Monitor",
    "EEG",
    "EMG/NCV",
    "PFT (Pulmonary Function Test)",
    "Endoscopy - Upper GI",
    "Colonoscopy",
    "Bronchoscopy",
    "Biopsy Report",
    "Histopathology",
    "Cytology",
    "FNAC Report",
    "Bone Density (DEXA)",
    "Mammography",
    "PET Scan",
    "Angiography",
    "General Checkup",
    "Specialist Consultation",
    "Surgery Report",
    "Discharge Summary",
    "Follow-up Report",
    "Emergency Report"
]

DEFAULT_VACCINE_NAMES = [
    "COVID-19 (Covishield)",
    "COVID-19 (Covaxin)",
    "COVID-19 (Pfizer-BioNTech)",
    "COVID-19 (Moderna)",
    "COVID-19 (Johnson & Johnson)",
    "COVID-19 (Sputnik V)",
    "Influenza (Flu) - Seasonal",
    "Hepatitis A",
    "Hepatitis B",
    "Hepatitis A+B Combined",
    "Typhoid",
    "MMR (Measles, Mumps, Rubella)",
    "Tetanus Toxoid (TT)",
    "Tdap (Tetanus, Diphtheria, Pertussis)",
    "DPT (Diphtheria, Pertussis, Tetanus)",
    "Polio (IPV)",
    "Polio (OPV)",
    "BCG (Tuberculosis)",
    "HPV (Human Papillomavirus)",
    "Varicella (Chickenpox)",
    "Pneumococcal",
    "Meningococcal",
    "Rotavirus",
    "Japanese Encephalitis",
    "Rabies",
    "Yellow Fever",
    "Cholera",
    "Haemophilus Influenzae Type B (Hib)",
    "Zoster (Shingles)"
]

SEVERITY_LEVELS = [
    {"value": "normal", "label": "Normal", "color": "success"},
    {"value": "need_attention", "label": "Need Attention", "color": "warning"},
    {"value": "critical", "label": "Critical", "color": "danger"}
]


def initialize_default_schemas():
    """Initialize blockchain with default medical schemas"""
    schema_chain = SchemaBlockchain()
    
    # Check if already initialized
    if len(schema_chain.blocks) > 0:
        return schema_chain
    
    # Vaccination Schema
    schema_chain.create_block(
        schema_id="SCHEMA_VAC_001",
        schema_name="Vaccination Card Schema",
        schema_type="vaccination",
        required_fields=[
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": True, "description": "Full name of the patient"},
            {"field_name": "vaccine_name", "field_type": "string", "required": True, "description": "Name of the vaccine administered"},
            {"field_name": "dose_number", "field_type": "string", "required": True, "description": "Dose number (1st, 2nd, Booster)"},
            {"field_name": "batch_number", "field_type": "string", "required": True, "description": "Vaccine batch number"},
            {"field_name": "vaccination_date", "field_type": "timestamp", "required": True, "description": "Date of vaccination"},
            {"field_name": "next_due_date", "field_type": "string", "required": False, "description": "Next dose due date"}
        ],
        allowed_values={
            "vaccine_names": DEFAULT_VACCINE_NAMES,
            "dose_numbers": ["1st Dose", "2nd Dose", "3rd Dose (Booster)", "4th Dose (Booster 2)", "Single Dose", "Annual"]
        },
        description="Standard schema for vaccination records as per government health regulations",
        created_by="System",
        version="1.0"
    )
    
    # Test Result Schema
    schema_chain.create_block(
        schema_id="SCHEMA_TEST_001",
        schema_name="Medical Test Result Schema",
        schema_type="test_result",
        required_fields=[
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": True, "description": "Full name of the patient"},
            {"field_name": "test_name", "field_type": "string", "required": True, "description": "Name of the medical test"},
            {"field_name": "test_result", "field_type": "string", "required": True, "description": "Result of the test"},
            {"field_name": "normal_range", "field_type": "string", "required": True, "description": "Normal range for the test"},
            {"field_name": "severity", "field_type": "string", "required": True, "description": "Severity level (normal/need_attention/critical)"},
            {"field_name": "test_date", "field_type": "timestamp", "required": True, "description": "Date of test"},
            {"field_name": "remarks", "field_type": "string", "required": False, "description": "Additional remarks"}
        ],
        allowed_values={
            "test_names": DEFAULT_TEST_NAMES,
            "severity_levels": SEVERITY_LEVELS
        },
        description="Standard schema for medical test results",
        created_by="System",
        version="1.0"
    )
    
    # Medical Report Schema
    schema_chain.create_block(
        schema_id="SCHEMA_REP_001",
        schema_name="Medical Report Schema",
        schema_type="medical_report",
        required_fields=[
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": True, "description": "Full name of the patient"},
            {"field_name": "report_type", "field_type": "string", "required": True, "description": "Type of medical report"},
            {"field_name": "report_data", "field_type": "string", "required": True, "description": "Detailed report content"},
            {"field_name": "diagnosis", "field_type": "string", "required": True, "description": "Medical diagnosis"},
            {"field_name": "severity", "field_type": "string", "required": True, "description": "Severity level (normal/need_attention/critical)"},
            {"field_name": "doctor_name", "field_type": "string", "required": True, "description": "Name of attending doctor"},
            {"field_name": "report_date", "field_type": "timestamp", "required": True, "description": "Date of report"}
        ],
        allowed_values={
            "report_types": DEFAULT_REPORT_TYPES,
            "severity_levels": SEVERITY_LEVELS
        },
        description="Standard schema for medical reports including X-rays, MRIs, etc.",
        created_by="System",
        version="1.0"
    )
    
    # General Record Schema
    schema_chain.create_block(
        schema_id="SCHEMA_GEN_001",
        schema_name="General Medical Record Schema",
        schema_type="general",
        required_fields=[
            {"field_name": "patient_id", "field_type": "string", "required": True, "description": "Unique patient identifier"},
            {"field_name": "patient_name", "field_type": "string", "required": True, "description": "Full name of the patient"},
            {"field_name": "record_type", "field_type": "string", "required": True, "description": "Type of record"},
            {"field_name": "record_data", "field_type": "string", "required": True, "description": "Record details"},
            {"field_name": "record_date", "field_type": "timestamp", "required": True, "description": "Date of record"}
        ],
        allowed_values={},
        description="General schema for miscellaneous medical records",
        created_by="System",
        version="1.0"
    )
    
    return schema_chain


# Global instance
schema_blockchain = SchemaBlockchain()