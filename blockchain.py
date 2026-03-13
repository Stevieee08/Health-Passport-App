import json
from web3 import Web3
from datetime import datetime

class BlockchainManager:
    def __init__(self, ganache_url="http://127.0.0.1:7545"):
        self.w3 = Web3(Web3.HTTPProvider(ganache_url))
        self.contract = None
        self.contract_address = None
        self.load_contract()
    
    def load_contract(self):
        try:
            with open("contract_data.json", "r") as file:
                contract_data = json.load(file)
                self.contract_address = contract_data["address"]
                abi = contract_data["abi"]
                self.contract = self.w3.eth.contract(
                    address=self.contract_address,
                    abi=abi
                )
                print(f"Contract loaded at: {self.contract_address}")
        except FileNotFoundError:
            print("Contract data not found. Please deploy the contract first.")
            self.contract = None
    
    def is_connected(self):
        return self.w3.is_connected() and self.contract is not None
    
    def get_account(self, index=0):
        return self.w3.eth.accounts[index]
    
    def add_medical_report(self, patient_id, patient_name, report_type, 
                          report_data, diagnosis, severity, doctor_name, account_index=0):
        """Add medical report with severity level"""
        if not self.is_connected():
            return False, "Not connected to blockchain"
        
        try:
            account = self.get_account(account_index)
            nonce = self.w3.eth.get_transaction_count(account)
            
            tx = self.contract.functions.addMedicalReport(
                patient_id, patient_name, report_type,
                report_data, diagnosis, severity, doctor_name
            ).build_transaction({
                "chainId": self.w3.eth.chain_id,
                "gasPrice": self.w3.eth.gas_price,
                "from": account,
                "nonce": nonce,
            })
            
            tx_hash = self.w3.eth.send_transaction(tx)
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
            
            return True, tx_receipt.transactionHash.hex()
        except Exception as e:
            return False, str(e)
    
    def add_test_result(self, patient_id, patient_name, test_name,
                       test_result, normal_range, severity, remarks, account_index=0):
        """Add test result with severity level"""
        if not self.is_connected():
            return False, "Not connected to blockchain"
        
        try:
            account = self.get_account(account_index)
            nonce = self.w3.eth.get_transaction_count(account)
            
            tx = self.contract.functions.addTestResult(
                patient_id, patient_name, test_name,
                test_result, normal_range, severity, remarks
            ).build_transaction({
                "chainId": self.w3.eth.chain_id,
                "gasPrice": self.w3.eth.gas_price,
                "from": account,
                "nonce": nonce,
            })
            
            tx_hash = self.w3.eth.send_transaction(tx)
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
            
            return True, tx_receipt.transactionHash.hex()
        except Exception as e:
            return False, str(e)
    
    def add_multiple_test_results(self, patient_id, patient_name, tests, account_index=0):
        """Add multiple test results at once"""
        if not self.is_connected():
            return False, "Not connected to blockchain"
        
        results = []
        for test in tests:
            success, result = self.add_test_result(
                patient_id, 
                patient_name, 
                test['test_name'],
                test['test_result'], 
                test['normal_range'], 
                test['severity'],
                test.get('remarks', ''),
                account_index
            )
            results.append({
                'test_name': test['test_name'],
                'success': success,
                'result': result
            })
        
        all_success = all(r['success'] for r in results)
        return all_success, results
    
    def add_vaccination_record(self, patient_id, patient_name, vaccine_name,
                              batch_number, dose_number, next_due_date, account_index=0):
        if not self.is_connected():
            return False, "Not connected to blockchain"
        
        try:
            account = self.get_account(account_index)
            nonce = self.w3.eth.get_transaction_count(account)
            
            tx = self.contract.functions.addVaccinationRecord(
                patient_id, patient_name, vaccine_name,
                batch_number, dose_number, next_due_date
            ).build_transaction({
                "chainId": self.w3.eth.chain_id,
                "gasPrice": self.w3.eth.gas_price,
                "from": account,
                "nonce": nonce,
            })
            
            tx_hash = self.w3.eth.send_transaction(tx)
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
            
            return True, tx_receipt.transactionHash.hex()
        except Exception as e:
            return False, str(e)
    
    def add_general_record(self, patient_id, patient_name, record_type,
                          record_data, account_index=0):
        if not self.is_connected():
            return False, "Not connected to blockchain"
        
        try:
            account = self.get_account(account_index)
            nonce = self.w3.eth.get_transaction_count(account)
            
            tx = self.contract.functions.addGeneralRecord(
                patient_id, patient_name, record_type, record_data
            ).build_transaction({
                "chainId": self.w3.eth.chain_id,
                "gasPrice": self.w3.eth.gas_price,
                "from": account,
                "nonce": nonce,
            })
            
            tx_hash = self.w3.eth.send_transaction(tx)
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
            
            return True, tx_receipt.transactionHash.hex()
        except Exception as e:
            return False, str(e)
    
    def get_all_medical_reports(self):
        if not self.is_connected():
            return []
        
        reports = []
        try:
            count = self.contract.functions.getMedicalReportsCount().call()
            for i in range(count):
                report = self.contract.functions.getMedicalReport(i).call()
                reports.append({
                    "id": report[0],
                    "patient_id": report[1],
                    "patient_name": report[2],
                    "report_type": report[3],
                    "report_data": report[4],
                    "diagnosis": report[5],
                    "severity": report[6],
                    "doctor_name": report[7],
                    "timestamp": datetime.fromtimestamp(report[8]).strftime('%Y-%m-%d %H:%M:%S'),
                    "added_by": report[9]
                })
        except Exception as e:
            print(f"Error fetching reports: {e}")
        
        return reports
    
    def get_all_test_results(self):
        if not self.is_connected():
            return []
        
        tests = []
        try:
            count = self.contract.functions.getTestResultsCount().call()
            for i in range(count):
                test = self.contract.functions.getTestResult(i).call()
                tests.append({
                    "id": test[0],
                    "patient_id": test[1],
                    "patient_name": test[2],
                    "test_name": test[3],
                    "test_result": test[4],
                    "normal_range": test[5],
                    "severity": test[6],
                    "remarks": test[7],
                    "timestamp": datetime.fromtimestamp(test[8]).strftime('%Y-%m-%d %H:%M:%S'),
                    "added_by": test[9]
                })
        except Exception as e:
            print(f"Error fetching tests: {e}")
        
        return tests
    
    def get_all_vaccination_records(self):
        if not self.is_connected():
            return []
        
        vaccinations = []
        try:
            count = self.contract.functions.getVaccinationRecordsCount().call()
            for i in range(count):
                vacc = self.contract.functions.getVaccinationRecord(i).call()
                vaccinations.append({
                    "id": vacc[0],
                    "patient_id": vacc[1],
                    "patient_name": vacc[2],
                    "vaccine_name": vacc[3],
                    "batch_number": vacc[4],
                    "dose_number": vacc[5],
                    "next_due_date": vacc[6],
                    "timestamp": datetime.fromtimestamp(vacc[7]).strftime('%Y-%m-%d %H:%M:%S'),
                    "added_by": vacc[8]
                })
        except Exception as e:
            print(f"Error fetching vaccinations: {e}")
        
        return vaccinations
    
    def get_all_general_records(self):
        if not self.is_connected():
            return []
        
        records = []
        try:
            count = self.contract.functions.getGeneralRecordsCount().call()
            for i in range(count):
                record = self.contract.functions.getGeneralRecord(i).call()
                records.append({
                    "id": record[0],
                    "patient_id": record[1],
                    "patient_name": record[2],
                    "record_type": record[3],
                    "record_data": record[4],
                    "timestamp": datetime.fromtimestamp(record[5]).strftime('%Y-%m-%d %H:%M:%S'),
                    "added_by": record[6]
                })
        except Exception as e:
            print(f"Error fetching records: {e}")
        
        return records
    
    def get_stats(self):
        if not self.is_connected():
            return {"reports": 0, "tests": 0, "vaccinations": 0, "general": 0}
        
        try:
            return {
                "reports": self.contract.functions.getMedicalReportsCount().call(),
                "tests": self.contract.functions.getTestResultsCount().call(),
                "vaccinations": self.contract.functions.getVaccinationRecordsCount().call(),
                "general": self.contract.functions.getGeneralRecordsCount().call()
            }
        except:
            return {"reports": 0, "tests": 0, "vaccinations": 0, "general": 0}

# Global blockchain manager instance
blockchain = BlockchainManager()