import json
import os
from web3 import Web3
from solcx import compile_standard, install_solc

def deploy_contract():
    # Install solidity compiler
    install_solc('0.8.0')
    
    # Connect to Ganache
    w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:7545"))
    
    if not w3.is_connected():
        print("Failed to connect to Ganache. Make sure it's running on port 7545")
        return None, None
    
    print(f"Connected to Ganache. Chain ID: {w3.eth.chain_id}")
    
    # Read the Solidity file
    with open("contracts/HospitalData.sol", "r") as file:
        hospital_data_file = file.read()
    
    # Compile the contract
    compiled_sol = compile_standard(
        {
            "language": "Solidity",
            "sources": {"HospitalData.sol": {"content": hospital_data_file}},
            "settings": {
                "outputSelection": {
                    "*": {
                        "*": ["abi", "metadata", "evm.bytecode", "evm.bytecode.sourceMap"]
                    }
                }
            },
        },
        solc_version="0.8.0",
    )
    
    # Get bytecode and ABI
    bytecode = compiled_sol["contracts"]["HospitalData.sol"]["HospitalData"]["evm"]["bytecode"]["object"]
    abi = json.loads(compiled_sol["contracts"]["HospitalData.sol"]["HospitalData"]["metadata"])["output"]["abi"]
    
    # Get the first account from Ganache
    account = w3.eth.accounts[0]
    
    # Create the contract
    HospitalData = w3.eth.contract(abi=abi, bytecode=bytecode)
    
    # Get nonce
    nonce = w3.eth.get_transaction_count(account)
    
    # Build transaction
    transaction = HospitalData.constructor().build_transaction(
        {
            "chainId": w3.eth.chain_id,
            "gasPrice": w3.eth.gas_price,
            "from": account,
            "nonce": nonce,
        }
    )
    
    # Sign and send transaction (Ganache doesn't require private key for accounts)
    tx_hash = w3.eth.send_transaction(transaction)
    tx_receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    
    contract_address = tx_receipt.contractAddress
    
    print(f"Contract deployed at: {contract_address}")
    
    # Save contract details
    contract_data = {
        "address": contract_address,
        "abi": abi
    }
    
    with open("contract_data.json", "w") as file:
        json.dump(contract_data, file, indent=4)
    
    print("Contract data saved to contract_data.json")
    
    return contract_address, abi

if __name__ == "__main__":
    deploy_contract()