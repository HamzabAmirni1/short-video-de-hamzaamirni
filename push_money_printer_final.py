from huggingface_hub import HfApi

api = HfApi()
token = ""
repo_id = "hamzaamirni16/shorts-generator-ai"
folder_to_upload = "."

print(f"Uploading files to Space: {repo_id}...")

ignore_patterns = [
    ".git", ".git/*", ".github", ".github/*", "venv", "venv/*", "__pycache__", "*/__pycache__/*",
    "config.json", "state.json", "geckodriver.log", "manual_log.txt",
    ".mp", ".mp/*", "Songs", "Songs/*", "google-maps-scraper-0.9.7", "google-maps-scraper-0.9.7/*",
    "hf_deploy", "hf_deploy/*", "hf_deploy_clean", "hf_deploy_clean/*", "scratch", "scratch/*",
    "check_*.py", "granular_upload.py", "migrate_to_hsabi.py",
    "push_*.py", "test_*.py", "test_*.wav", "test_*.mp4", "test_*.png",
    "upload_*.py", "sync_hf.py", "verify_new_token.py", "create_new_space.py",
    "*.exe", ".DS_Store", "docs", "docs/*"
]

try:
    api.upload_folder(
        folder_path=folder_to_upload,
        repo_id=repo_id,
        repo_type="space",
        token=token,
        ignore_patterns=ignore_patterns,
        delete_patterns=None,
        commit_message="Update pipeline and prompts for new niche"
    )
    print("Upload successful!")
except Exception as e:
    print(f"Upload failed: {e}")
