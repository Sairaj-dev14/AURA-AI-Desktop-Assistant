<div align="center">

  <img src="assets/AURA_BANNER.png" width="100%" alt="AURA AI Banner">

  <h1>AURA — AI Desktop Assistant</h1>

  <h3>Think • Assist • Automate</h3>

  <p>
    An intelligent Python-based desktop assistant combining
    voice interaction, AI intelligence, screen vision and desktop automation.
  </p>

  <p><strong>More than an assistant. AURA.</strong></p>

</div>

---

---

## 🧠 About AURA

AURA is a personal AI desktop assistant designed to make everyday computer interactions smarter and more natural.

It combines artificial intelligence, voice commands, visual understanding and computer automation into a single desktop application.

The goal is to create an assistant that doesn't just answer questions but can also understand your screen and help you interact with your computer.

## ✨ Key Features

### 🎙️ Voice Interaction
- Wake-word activation.
- Natural voice commands.
- Speech recognition.
- Text-to-speech responses.
- Hands-free interaction.

### 👁️ Screen Vision
- Screen capture.
- Visual content analysis.
- AI-powered screen understanding.
- Context-aware assistance.

### ⚙️ Desktop Automation
- Application launching.
- Website navigation.
- File and folder operations.
- Window management.
- Keyboard and mouse automation.

### 🧠 AI Intelligence
- Local AI inference using Ollama.
- Qwen-based language model integration.
- Context-aware responses.
- AI-assisted tasks.

### 🖥️ Desktop Interface
- Custom black neural-themed interface.
- Interactive assistant experience.
- Integrated system utilities.
- Voice-based interaction.

---

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| Python | Core development |
| Ollama | Local AI inference |
| Qwen 2.5 | Language model |
| Qwen2.5-VL | Visual AI model |
| SpeechRecognition | Speech recognition |
| SoundDevice | Audio input |
| pyttsx3 | Text-to-speech |
| PyAutoGUI | Desktop automation |
| Pillow | Image processing |
| Tkinter | Desktop interface |

---

## 📂 Project Structure

```text
AURA-AI/
│
├── assets/
│   └── aura-banner.png
│
├── AURA_BLACK_NEURAL_UI.py
├── computer_tools.py
├── requirements.txt
├── README.md
└── .gitignore
```

---

## 🚀 Installation Guide

### 1. Clone the Repository

```bash
git clone https://github.com/Sairaj-dev14/AURA-AI-Desktop-Assistant.git
```

### 2. Navigate to the Project

```bash
cd AURA-AI-Desktop-Assistant
```

### 3. Create a Virtual Environment

```bash
python -m venv .venv
```

### 4. Activate the Environment

Windows:

```powershell
.venv\Scripts\activate
```

### 5. Install Dependencies

```bash
pip install -r requirements.txt
```

### 6. Install Ollama

Download Ollama:

https://ollama.com/

Pull the language model used by the project:

```bash
ollama pull qwen2.5:7b
```

Make sure Ollama is running and that your configured models are available.

### 7. Launch AURA

```bash
python AURA_BLACK_NEURAL_UI.py
```

---

## ⚙️ Configuration

AURA uses local model configuration through Ollama.

Depending on your setup, configure:

- Ollama server address.
- Language model.
- Vision model.
- Microphone input.
- Voice settings.

Keep private credentials and configuration in your local `.env` file.

**Never upload API keys, passwords or other secrets to GitHub.**

---

## 🔮 Future Development

Planned areas of improvement:

- Enhanced contextual memory.
- Faster voice processing.
- Advanced screen understanding.
- Expanded desktop automation.
- Additional application integrations.
- Improved conversational intelligence.

---

## 👨‍💻 Developer

**Sairaj Savale**

Built with Python, curiosity and a passion for Artificial Intelligence.

---

<div align="center">

### MORE THAN AN ASSISTANT. AURA.

⭐ If you find this project interesting, consider starring the repository!

[GitHub Profile](https://github.com/Sairaj-dev14) · [AURA Repository](https://github.com/Sairaj-dev14/AURA-AI-Desktop-Assistant)

</div>