import hashlib
import json
import os
import secrets
from datetime import datetime

class HealthPassportBlockchain:
    """Blockchain for storing health passport credentials"""
    
    def __init__(self, gen=False):
        self.db_file = "healthPassportDatabase.json"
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
    
    def generate_cryptographic_key(self):
        """Generate a unique cryptographic key"""
        return secrets.token_hex(32)  # 64 character hex string
    
    def create_health_passport(self, patient_id, schema_id, passport_data, 
                               verification_status, issued_by):
        """
        Create a new health passport entry in the blockchain
        
        Args:
            patient_id: Patient's unique identifier
            schema_id: Schema used for this passport
            passport_data: The health data included in passport
            verification_status: Whether the passport is verified (pass/fail)
            issued_by: Hospital staff who issued the passport
        
        Returns:
            The created block with cryptographic_key
        """
        cryptographic_key = self.generate_cryptographic_key()
        
        block = {
            'index': len(self.blocks),
            'patient_id': patient_id,
            'schema_id': schema_id,
            'cryptographic_key': cryptographic_key,
            'passport_data': passport_data,
            'verification_status': verification_status,
            'verification_details': {},
            'issued_by': issued_by,
            'issued_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'is_active': True,
            'action': 'ISSUE'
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
    
    def verify_passport(self, patient_id, cryptographic_key):
        """
        Verify if a patient_id and cryptographic_key combination exists
        
        Returns:
            Tuple: (is_valid, passport_data or None)
        """
        for block in reversed(self.blocks):
            if (block['patient_id'] == patient_id and 
                block['cryptographic_key'] == cryptographic_key and
                block['is_active']):
                return True, block
        return False, None
    
    def get_passport_by_key(self, cryptographic_key):
        """Get passport by cryptographic key"""
        for block in reversed(self.blocks):
            if block['cryptographic_key'] == cryptographic_key and block['is_active']:
                return block
        return None
    
    def get_passports_by_patient(self, patient_id):
        """Get all passports for a patient"""
        passports = []
        passport_dict = {}
        
        for block in self.blocks:
            if block['patient_id'] == patient_id:
                key = f"{block['schema_id']}_{block['cryptographic_key']}"
                passport_dict[key] = block
        
        return list(passport_dict.values())
    
    def revoke_passport(self, cryptographic_key, revoked_by):
        """Revoke a health passport"""
        passport = self.get_passport_by_key(cryptographic_key)
        if not passport:
            return None
        
        block = {
            'index': len(self.blocks),
            'patient_id': passport['patient_id'],
            'schema_id': passport['schema_id'],
            'cryptographic_key': cryptographic_key,
            'passport_data': passport['passport_data'],
            'verification_status': passport['verification_status'],
            'verification_details': passport.get('verification_details', {}),
            'issued_by': passport['issued_by'],
            'issued_at': passport['issued_at'],
            'revoked_by': revoked_by,
            'revoked_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'is_active': False,
            'action': 'REVOKE',
            'previous_version_index': passport['index']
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
    
    def validate_blockchain(self):
        """Validate the entire blockchain"""
        if len(self.blocks) == 0:
            return True
        
        for i in range(len(self.blocks) - 1):
            if self.blocks[i]['hash'] != self.blocks[i + 1]['previous_hash']:
                return False
        return True
    
    def get_all_blocks(self):
        """Get all blocks"""
        return self.blocks
    
    def get_statistics(self):
        """Get passport statistics"""
        total = len(self.blocks)
        active = sum(1 for b in self.blocks if b['is_active'] and b['action'] == 'ISSUE')
        revoked = sum(1 for b in self.blocks if b['action'] == 'REVOKE')
        verified = sum(1 for b in self.blocks if b['is_active'] and b['verification_status'] == 'passed')
        
        return {
            'total_issued': total,
            'active': active,
            'revoked': revoked,
            'verified': verified
        }


# Global instance
health_passport_blockchain = HealthPassportBlockchain()