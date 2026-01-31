


Windows
1. Install
https://github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer/releases



macOS

1. Install Homebrew (if not already)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

2. Install required libraries
brew install pango cairo gdk-pixbuf libffi

3. Better to do
pip uninstall weasyprint -y
pip install weasyprint


4. Verify installation
python -c "from weasyprint import HTML; print('WeasyPrint OK')"
