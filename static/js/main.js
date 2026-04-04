document.addEventListener('DOMContentLoaded', () => {
    // Theme toggle setup
    const toggleBtn = document.getElementById('theme-toggle');
    if (toggleBtn) {
        if (localStorage.getItem('theme') === 'dark') {
            document.body.setAttribute('data-theme', 'dark');
            toggleBtn.innerHTML = '☀️ Light Mode';
        }
        toggleBtn.addEventListener('click', () => {
            if (document.body.getAttribute('data-theme') === 'dark') {
                document.body.removeAttribute('data-theme');
                localStorage.setItem('theme', 'light');
                toggleBtn.innerHTML = '🌙 Dark Mode';
            } else {
                document.body.setAttribute('data-theme', 'dark');
                localStorage.setItem('theme', 'dark');
                toggleBtn.innerHTML = '☀️ Light Mode';
            }
        });
    }

    // Only run smart alerts if we are patient or caregiver (we have a valid session)
    if(window.USER_ROLE) {
        startSmartAlerts();
    }
});

let medicinesList = [];
let voiceInterval;
let alertActive = false;
let currentMed = null;
let retryCount = 0;
let snoozeTimeStr = null;

async function fetchMedicines() {
    try {
        const res = await fetch('/api/medicines_today');
        medicinesList = await res.json();
    } catch(err) {
        console.error("Failed to fetch medicines", err);
    }
}

function startSmartAlerts() {
    fetchMedicines();
    // Refresh list every 5 minutes
    setInterval(fetchMedicines, 5 * 60 * 1000);

    // Check time every 10 seconds
    setInterval(checkMedicineTime, 10000);
}

function checkMedicineTime() {
    if(alertActive) return;

    const now = new Date();
    const currentHours = String(now.getHours()).padStart(2, '0');
    const currentMinutes = String(now.getMinutes()).padStart(2, '0');
    const currentTimeStr = `${currentHours}:${currentMinutes}`;
    const todayStr = now.toISOString().split('T')[0];

    for(let med of medicinesList) {
        // If system is snoozed, check snooze time, else check exact time match
        let targetTime = (snoozeTimeStr && currentMed === med) ? snoozeTimeStr : med.time;
        
        if(targetTime === currentTimeStr) {
            const alreadyTaken = localStorage.getItem(`taken_${med.id}_${todayStr}`);
            if(!alreadyTaken && !alertActive) {
                triggerAlert(med);
                break;
            }
        }
    }
}

function triggerAlert(med) {
    alertActive = true;
    currentMed = med;
    const modal = document.getElementById('alert-modal');
    modal.style.display = 'flex';
    
    document.getElementById('alert-name').innerText = "Time to take: " + med.name;
    document.getElementById('alert-dosage').innerText = "Dosage: " + med.dosage;
    document.getElementById('alert-time').innerText = "Scheduled Time: " + med.time;
    
    const imgEl = document.getElementById('alert-img');
    if(med.image) {
        imgEl.src = '/static/uploads/' + med.image;
        imgEl.style.display = 'block';
    } else {
        imgEl.style.display = 'none';
    }

    playVoiceAlert(med);
    
    // Auto-retry logic if no response after 2 minutes
    setTimeout(() => {
        if(alertActive && currentMed === med) {
            retryCount++;
            if(retryCount < 3) {
                // Snooze for 10 min automatically
                snoozeMedicine(true);
            } else {
                // Auto skip
                skipMedicine(true);
            }
        }
    }, 2 * 60 * 1000); // Wait 2 mins for interaction
}

function playVoiceAlert(med) {
    if(!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    
    let lang = "en-US";
    const langSelect = document.getElementById('voice-lang');
    if(langSelect) {
        lang = langSelect.value;
    }

    let msg = new SpeechSynthesisUtterance();
    
    if(lang.startsWith('hi')) {
        msg.text = `कृप्या अपनी ${med.name} दवा लें। खुराक है ${med.dosage}।`;
    } else if(lang.startsWith('te')) {
        msg.text = `దయచేసి మీ ${med.name} మందులని తీసుకోండి. మోతాదు ${med.dosage}.`;
    } else {
        msg.text = `It is time to take your medicine, ${med.name}. The dosage is ${med.dosage}. Please take it now.`;
    }

    msg.lang = lang;
    msg.rate = 0.9;
    msg.pitch = 1;
    
    window.speechSynthesis.speak(msg);

    // Repeat voice every 30 seconds while alert is active
    if(voiceInterval) clearInterval(voiceInterval);
    voiceInterval = setInterval(() => {
        if(alertActive) {
            window.speechSynthesis.speak(msg);
        } else {
            clearInterval(voiceInterval);
        }
    }, 30000);
}

function closeAlert() {
    alertActive = false;
    currentMed = null;
    snoozeTimeStr = null;
    document.getElementById('alert-modal').style.display = 'none';
    if('speechSynthesis' in window) window.speechSynthesis.cancel();
    if(voiceInterval) clearInterval(voiceInterval);
}

window.takeMedicine = function() {
    const todayStr = new Date().toISOString().split('T')[0];
    localStorage.setItem(`taken_${currentMed.id}_${todayStr}`, "true");
    
    // Need voice feedback
    let fb = new SpeechSynthesisUtterance("Great job!");
    window.speechSynthesis.speak(fb);
    
    // Log to backend could be added here via fetch to a new endpoint.
    closeAlert();
}

window.snoozeMedicine = function(auto = false) {
    const now = new Date();
    // Add 10 minutes
    now.setMinutes(now.getMinutes() + 10);
    const h = String(now.getHours()).padStart(2, '0');
    const m = String(now.getMinutes()).padStart(2, '0');
    snoozeTimeStr = `${h}:${m}`;
    
    if(!auto) {
        let fb = new SpeechSynthesisUtterance("Reminder snoozed for 10 minutes.");
        window.speechSynthesis.speak(fb);
    }
    
    alertActive = false;
    document.getElementById('alert-modal').style.display = 'none';
    if('speechSynthesis' in window) window.speechSynthesis.cancel();
    if(voiceInterval) clearInterval(voiceInterval);
}

window.skipMedicine = function(auto = false) {
    const todayStr = new Date().toISOString().split('T')[0];
    localStorage.setItem(`taken_${currentMed.id}_${todayStr}`, "skipped"); // mark as done to not trigger again today
    
    if(!auto) {
        let fb = new SpeechSynthesisUtterance("Medicine skipped.");
        window.speechSynthesis.speak(fb);
    }
    closeAlert();
}
