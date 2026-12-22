# Contribution Guide

Thank you for your interest in contributing to LibraryAssembler! To ensure a smooth and collaborative contribution process, please follow the guidelines below.

## Getting Started

### 1. Clone the Repository
Start by cloning the repository to your local machine. Use the following commands:
```bash
# Clone the repository
git clone https://github.com/yourusername/LibraryAssembler.git
# Navigate to the project directory
cd LibraryAssembler
```

### 2. Set Up a Virtual Environment
Create a virtual environment to manage dependencies for your development environment.

**For Unix/macOS:**
```bash
python3 -m venv env
source env/bin/activate
```

**For Windows:**
```bash
python -m venv env
env\Scripts\activate
```

Then, install the required dependencies:
```bash
pip install -r requirements.txt
```

### 3. Run Tests
Before making any changes, ensure all existing tests pass. Run the following command:
```bash
pytest
```

The tests run on SQLite by default, with nothing to set up. LibraryAssembler keeps its schema portable to PostgreSQL (ADR 0004), and CI runs the whole suite on both engines, so a change that passes locally on SQLite can still fail there. To run the suite on PostgreSQL yourself, install the driver and point the tests at a server whose user may create databases (each test makes and drops a database of its own, so use a throwaway server):
```bash
pip install -e ".[dev,postgres]"
docker run -d --name la-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:55432:5432 postgres:18
LIBRARYASSEMBLER_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:55432/postgres pytest
```
`LIBRARYASSEMBLER_TEST_DATABASE_URL` is read by the tests only, never by the application. Write SQL that runs on both engines: `tests/test_portability.py` fails on SQLite-only SQL such as `rowid`, `PRAGMA` or `AUTOINCREMENT`.

## Making Changes

### 1. Create a New Branch
To keep your work organized and independent of the main branch, check out a new branch:
```bash
git checkout -b feature/your-feature-name
```

### 2. Make Your Changes
Edit the codebase according to the feature or fix you're working on. Make sure to follow the projects code style and comment your code where applicable.

### 3. Commit Your Changes
Once youve completed your work, add and commit your changes:
```bash
# Add all changes
git add .

# Commit with a descriptive message
git commit -m "Description of the changes made"
```

### 4. Push Your Branch to the Remote Repository
After committing your changes, push your branch to the repository:
```bash
git push origin feature/your-feature-name
```

## Opening a Pull Request
To merge your changes into the main project, submit a pull request:

1. Navigate to the [GitHub Repository](https://github.com/yourusername/LibraryAssembler).
2. Click on the **New Pull Request** button.
3. Select your branch and provide a clear title and description for your pull request.
4. Submit your pull request.

Your pull request will be reviewed by the project maintainers and other contributors. Please address any feedback promptly.

## Code Review Process
The review process ensures high-quality contributions and alignment with project guidelines. Follow these principles:

1. **Readability Matters:** Ensure your code is clean and well-documented.
2. **Write Tests:** Include unit tests for new functionality wherever applicable.
3. **Feedback Handling:** Be prompt and responsive when addressing review comments.

### Note
For significant changes, consider discussing them with the maintainers before you start. Use the [Discussions](https://github.com/yourusername/LibraryAssembler/discussions) or issues tracker to propose ideas early.

---

Thank you for contributing to LibraryAssembler! Together, we can create an amazing tool for digital library organization.