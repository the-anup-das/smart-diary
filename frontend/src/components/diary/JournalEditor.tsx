"use client"
import * as React from "react"
import { useEditor, EditorContent } from '@tiptap/react'
import { Extension } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import Placeholder from '@tiptap/extension-placeholder'
import Image from '@tiptap/extension-image'
import { FeedbackDashboard } from "./FeedbackDashboard"
import { EchoesWidget } from "./EchoesWidget"
import { MorningIntentions } from "./MorningIntentions"
import { OnThisDay } from "./OnThisDay"
import { DecisionNudge } from "./DecisionNudge"
import { CheckCircle2, Trash, Maximize2, Minimize2 } from "lucide-react"
import { DeleteConfirmationModal } from "./DeleteConfirmationModal"
import { SaveStatus } from "./SaveStatus"
import { showText } from "./showText"
import Link from "next/link"
import { useNetworkStatus } from "@/lib/useNetworkStatus"
import { localDay, shouldOpenNewDay } from "@/lib/day"
import type { SaverEvent, SaveState } from "@/lib/entrySaver"
import { loadEntry } from "@/lib/loadEntry"
import { savers, type OpenDay, type OtherDays } from "@/lib/savers"
import { VoiceRecorder } from "./VoiceRecorder"
import { TemplatePicker, TEMPLATES } from "./TemplatePicker"
import { MoodCheckin } from "@/components/wellbeing/MoodCheckin"
import { ReflectingIndicator } from "@/components/ui/ReflectingIndicator"
import { LoopNudge, detectLoopScore } from "@/components/calm/LoopNudge"
import { ThreeMinuteReset } from "@/components/calm/ThreeMinuteReset"
import Typography from '@tiptap/extension-typography'
import { TaskList, TaskItem } from '@tiptap/extension-list'
import { WordCompletion } from './extensions/WordCompletion'
import { loadVocabulary, type CompletionIndex } from '@/lib/wordCompletion'
import { WritingGoalChip } from './WritingGoalChip'
import { diffPreferences, patchPreferences } from "@/lib/preferences"
import { ANALYSIS_FAILED } from "@/lib/decisionAnalysis"
import { detailOf } from "@/lib/serverSettings"
import { usePerson, usePersonFetch } from "@/lib/usePersonFetch"

// Inside a list, Tab must ALWAYS stay in the editor: indent when possible,
// otherwise do nothing. Without this, an impossible indent (e.g. the first
// bullet) lets the browser move focus out of the editor mid-writing.
const ListTabKeymap = Extension.create({
  name: 'listTabKeymap',
  addKeyboardShortcuts() {
    return {
      Tab: () => {
        if (!this.editor.isActive('listItem')) return false
        this.editor.commands.sinkListItem('listItem')
        return true
      },
      'Shift-Tab': () => {
        if (!this.editor.isActive('listItem')) return false
        this.editor.commands.liftListItem('listItem')
        return true
      },
    }
  },
})

const REFLECTING_MESSAGES = [
  "Reading your day…",
  "Noticing patterns…",
  "Measuring your energy…",
  "Writing your reflection…",
]

const NOTICES = {
  conflict: "This day was also edited on another device. Both versions are on the page, the other one first.",
  restored: "Unsaved text from this device was restored.",
  outdated: "This page is newer than the server. Reload it. What you write is kept on this device.",
  loadFailed: "Could not load this day from the server. Anything you write is kept on this device.",
}

type Notice = keyof typeof NOTICES
const withoutServerNotice = (notice: Notice | null) => (notice === "loadFailed" || notice === "outdated" ? null : notice)

export function JournalEditor({ entryDate = null }: { entryDate?: string | null }) {
  const person = usePerson()
  const personFetch = usePersonFetch()
  const isOnline = useNetworkStatus()
  // Fixed while the page is open, so an entry written past midnight stays on the day it was started.
  // A day that has not come yet opens today.
  const [openedDate] = React.useState(() => (entryDate && entryDate <= localDay() ? entryDate : null))
  const [day] = React.useState(() => openedDate ?? localDay())
  const [isBackdate] = React.useState(() => day !== localDay())
  const [loading, setLoading] = React.useState(true)
  const [saveState, setSaveState] = React.useState<SaveState | null>(null)
  const [notice, setNotice] = React.useState<Notice | null>(null)
  const [otherDays, setOtherDays] = React.useState<OtherDays>({ count: 0, unstored: false })
  const openDayRef = React.useRef<OpenDay | null>(null)
  const textKeptRef = React.useRef(true)
  // Set when another version was added to the page, for a delete that must not remove it unseen.
  const mergedRef = React.useRef(false)
  const lastTypedRef = React.useRef<number | null>(null)
  const [isProcessing, setIsProcessing] = React.useState(false)
  const [processStage, setProcessStage] = React.useState<string>("")
  const [feedbackData, setFeedbackData] = React.useState<any>(null)
  const [aiError, setAiError] = React.useState<string | null>(null)
  const [currentEntryId, setCurrentEntryId] = React.useState<string | null>(null)
  const [showIntentions, setShowIntentions] = React.useState(false)
  const [prefsLoaded, setPrefsLoaded] = React.useState(false)
  const [arrivalMood, setArrivalMood] = React.useState<number | null>(null)
  const [preferences, setPreferences] = React.useState<any>({})
  const [showDeleteModal, setShowDeleteModal] = React.useState(false)
  const [isVoiceRecording, setIsVoiceRecording] = React.useState(false)
  const [zenMode, setZenMode] = React.useState(false)
  const [sttEnabled, setSttEnabled] = React.useState(false)
  const [sttModel, setSttModel] = React.useState<string>("")
  // Live overthinking nudge: a cheap phrase heuristic on the text being written (see LoopNudge).
  const [loopScore, setLoopScore] = React.useState(0)
  const [nudgeResetOpen, setNudgeResetOpen] = React.useState(false)
  const [resetDoneToday, setResetDoneToday] = React.useState(false)
  // Writing experience: readable width, typewriter scrolling and Tab word completion (see AppearanceSettings).
  const preferencesRef = React.useRef<any>({})
  const completionIndexRef = React.useRef<CompletionIndex | null>(null)
  const scrollRef = React.useRef<HTMLDivElement | null>(null)
  const [widgetsPinned, setWidgetsPinned] = React.useState(false)
  // Goal and streak in the header, and a gentle nudge when the writer stalls below the goal.
  const [streakInfo, setStreakInfo] = React.useState<{ streak: number; wroteToday: boolean }>({ streak: 0, wroteToday: false })
  const [stuck, setStuck] = React.useState(false)
  // Live word count: the editor does not re-render on every keystroke, so the count is kept in state.
  const [liveWords, setLiveWords] = React.useState(0)
  const idleRef = React.useRef<NodeJS.Timeout | null>(null)
  const typeQueueRef = React.useRef<string[]>([])

  React.useEffect(() => {
    personFetch("/api/users/me")
      .then(res => res.json())
      .then(data => {
        if (!data.detail && data.preferences) {
          setPreferences(data.preferences)
          const today = localDay()
          setArrivalMood(data.preferences.arrival_moods?.[today] ?? null)
        }
        setPrefsLoaded(true)
      })
      .catch(() => setPrefsLoaded(true))
  }, [personFetch])

  React.useEffect(() => { preferencesRef.current = preferences }, [preferences])

  React.useEffect(() => {
    let cancelled = false
    personFetch(`/api/entries/streak?tz_offset=${-new Date().getTimezoneOffset()}`)
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (!cancelled && data && typeof data.streak === 'number') setStreakInfo(data) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [currentEntryId, personFetch])

  React.useEffect(() => () => { if (idleRef.current) clearTimeout(idleRef.current) }, [])

  React.useEffect(() => {
    let cancelled = false
    loadVocabulary(person, personFetch).then(index => { if (!cancelled) completionIndexRef.current = index })
    return () => { cancelled = true }
  }, [person, personFetch])

  // Typewriter scrolling: keep the line being typed a little above the middle of the writing area.
  const typewriterScroll = React.useCallback((ed: any) => {
    if (preferencesRef.current?.typewriter === false) return
    const container = scrollRef.current
    if (!container || !ed?.view?.hasFocus?.()) return
    let coords: { top: number } | null = null
    try { coords = ed.view.coordsAtPos(ed.state.selection.from) } catch { return }
    if (!coords) return
    const rect = container.getBoundingClientRect()
    const delta = coords.top - (rect.top + rect.height * 0.42)
    if (Math.abs(delta) > 28) container.scrollTop += delta
  }, [])

  // Pennebaker expressive-writing program: next day (1-4) or null when done
  const expressiveDaysDone: string[] = preferences?.expressive?.days_done || []
  const programDay = expressiveDaysDone.length < 4 ? expressiveDaysDone.length + 1 : null

  const markProgramDay = React.useCallback(() => {
    const today = localDay()
    if (expressiveDaysDone.includes(today)) return
    const newPrefs = {
      ...preferences,
      expressive: { days_done: [...expressiveDaysDone, today] },
    }
    setPreferences(newPrefs)
    void patchPreferences(diffPreferences(preferences, newPrefs), personFetch)
  }, [preferences, expressiveDaysDone, personFetch])

  // Check if STT is configured and kick off a background model warm-up
  React.useEffect(() => {
    personFetch("/api/voice/status")
      .then(res => res.json())
      .then(data => {
        if (data.enabled) {
          setSttEnabled(true)
          if (data.model) setSttModel(data.model)
          personFetch("/api/voice/warm", { method: "POST" }).catch(() => {})
        }
      })
      .catch(() => {})
  }, [personFetch])

  const refreshCounts = React.useCallback((text: string) => {
    setLoopScore(detectLoopScore(text))
    setLiveWords(text.trim().split(/\s+/).filter(w => w.length > 0).length)
  }, [])

  const editor = useEditor({
    immediatelyRender: false,
    extensions: [
      StarterKit,
      ListTabKeymap,
      Image,
      Typography,
      TaskList,
      TaskItem.configure({ nested: true }),
      WordCompletion.configure({
        getIndex: () => completionIndexRef.current,
        isEnabled: () => preferencesRef.current?.word_completion !== false,
        minPrefix: 3,
      }),
      Placeholder.configure({
        placeholder: "What's heavily occupying your thoughts today? (Use '-' for bullets or '#' for headers)",
        emptyEditorClass: 'cursor-text before:content-[attr(data-placeholder)] before:absolute before:text-gray-600 before:opacity-50 before:pointer-events-none',
      }),
    ],
    content: "",
    editable: !loading,
    editorProps: {
      attributes: {
        class: 'prose dark:prose-invert prose-lg md:prose-xl max-w-none focus:outline-none min-h-[400px]',
      },
      scrollThreshold: 200,
      scrollMargin: 200,
    },
    onUpdate: ({ editor }) => {
      const saver = openDayRef.current?.saver()
      if (!saver) return
      lastTypedRef.current = Date.now()
      // Clear transient AI engine errors when the user resumes typing
      if (aiError) setAiError(null);
      refreshCounts(editor.getText())
      typewriterScroll(editor)
      setStuck(false)
      if (idleRef.current) clearTimeout(idleRef.current)
      idleRef.current = setTimeout(() => setStuck(true), 30000)

      setSaveState({ status: "saving" })
      saver.changed()
    }
  })

  // A recording or a reflection must not be cut off by moving to a new day.
  const busyRef = React.useRef(false)
  React.useEffect(() => { busyRef.current = isVoiceRecording || isProcessing }, [isVoiceRecording, isProcessing])

  // The day's saver outlives this page: it takes over the last text when the page closes.
  React.useEffect(() => {
    if (!editor) return

    const onEvent = (event: SaverEvent) => {
      if (event.status === "opened") {
        setCurrentEntryId(event.id)
        setShowIntentions(editor.getHTML().length < 15 && !isBackdate)
        setNotice(event.merged ? "conflict" : !event.loaded ? "loadFailed" : event.restored ? "restored" : null)
        setSaveState(null)
        editor.setEditable(true, false)
        setLoading(false)
        return
      }
      if (event.status === "conflict") {
        mergedRef.current = true
        if (event.kind === "both") setNotice("conflict")
        return
      }
      if (event.status === "outdated") {
        setNotice("outdated")
        return
      }
      if ("stored" in event) {
        textKeptRef.current = event.stored
        // They say that the text is kept on this device.
        if (!event.stored) setNotice(withoutServerNotice)
      }
      if (event.status === "saving") completionIndexRef.current?.learn(editor.getText())
      if (event.status === "saved") {
        setCurrentEntryId(event.id)
        setNotice(withoutServerNotice)
        // Text typed during the save has its own save coming.
        if (openDayRef.current?.saver()?.isDirty()) return
      }
      setSaveState(event)
    }

    const openDay = savers.open(day, {
      getContent: () => editor.getHTML(),
      showText: (html) => {
        showText(editor, html)
        refreshCounts(editor.getText())
      },
      onEvent,
      onOtherDays: setOtherDays,
    })
    openDayRef.current = openDay
    return () => {
      openDayRef.current = null
      openDay.close()
    }
  }, [editor, day, isBackdate, refreshCounts])

  // A page left open overnight opens the new day when the writer comes back to it.
  React.useEffect(() => {
    const followDay = async () => {
      const saver = openDayRef.current?.saver()
      const due = (unsaved: boolean) => shouldOpenNewDay({
        entryDate: openedDate, day, lastTypedAt: lastTypedRef.current, unsaved, busy: busyRef.current, now: Date.now(),
      })
      if (!saver || !due(false)) return
      if (saver.isDirty()) await saver.flush()
      // A full load would also drop text of other days that exists only in this window.
      const mayGo = () => due(saver.isDirty() || savers.hasUnstored())
      if (!mayGo()) return
      // Without a server the new page could not open, so this one stays.
      const today = await loadEntry(localDay())
      if (today.status === "loaded" && mayGo()) window.location.assign("/")
    }
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") void followDay()
    }
    document.addEventListener("visibilitychange", onVisibilityChange)
    return () => document.removeEventListener("visibilitychange", onVisibilityChange)
  }, [day, openedDate])

  const insertTemplateByKey = React.useCallback((key: string) => {
    const template = TEMPLATES.find(t => t.key === key)
    if (!template || !editor) return
    editor.commands.insertContentAt(editor.state.doc.content.size, template.html)
    editor.commands.focus('end')
  }, [editor])

  async function handleSaveAndReflect() {
    const saver = openDayRef.current?.saver();
    if (!saver) return;

    setIsProcessing(true);
    setFeedbackData(null);
    setAiError(null);

    // Step 1: Force-save the current draft immediately (bypass debounce)
    setProcessStage("Saving entry...");
    const saved = await saver.flush();
    if (saved.status !== "saved") {
      setAiError(`Could not save, so nothing was analysed. ${textKeptRef.current ? "Your text is kept on this device." : "Keep this page open."}`);
      setIsProcessing(false);
      setProcessStage("");
      return;
    }

    // Step 2: Trigger AI analysis
    setProcessStage("Reflecting with AI...");
    try {
      const res = await personFetch('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ date: day }),
      });
      const rawText = await res.text();
      
      if (!res.ok) {
        try {
          const errData = JSON.parse(rawText);
          setAiError(errData.error || detailOf(errData) || ANALYSIS_FAILED);
        } catch {
          setAiError(ANALYSIS_FAILED);
        }
        return;
      }
      
      const data = JSON.parse(rawText);
      if (data.success) {
        setFeedbackData(data.feedback);
      } else {
        setAiError(data.error || ANALYSIS_FAILED);
      }
    } catch {
      setAiError(ANALYSIS_FAILED);
    } finally {
      setIsProcessing(false);
      setProcessStage("");
    }
  }

  async function handleDelete() {
    if (!currentEntryId) return;
    if (!isOnline) {
      setAiError("Deletion requires an active network connection to sync with the cloud.");
      return;
    }
    setShowDeleteModal(true);
  }

  async function confirmDelete() {
    if (!currentEntryId) return;
    // A save that is still running would bring the entry back.
    const saver = openDayRef.current?.saver();
    mergedRef.current = false;
    if (saver?.isDirty()) await saver.flush();
    if (mergedRef.current) {
      // The writer has not seen the text that would be deleted with it.
      setShowDeleteModal(false);
      return;
    }
    const res = await personFetch(`/api/entries/${currentEntryId}`, { method: 'DELETE' });
    if (res.ok) {
      editor?.commands.setContent("", { emitUpdate: false });
      refreshCounts("");
      saver?.deleted();
      setCurrentEntryId(null);
      setFeedbackData(null);
      setSaveState(null);
      setNotice(null);
      setShowDeleteModal(false);
    }
  }

  // Escape exits focus mode
  React.useEffect(() => {
    if (!zenMode) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setZenMode(false)
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [zenMode])

  const handleSelectIntention = (prompt: string) => {
    if (editor) {
      editor.commands.focus('end');
      editor.commands.insertContent(`<h2>${prompt}</h2><p></p>`);
      setShowIntentions(false);
    }
  }

  // Lets the 3-Minute Reset drop a one-line reflection into today's entry (the book suggests journaling the effect).
  const handleAppendToEntry = (text: string) => {
    if (!editor || !text.trim()) return
    editor.commands.focus('end')
    editor.commands.insertContent({ type: 'paragraph', content: [{ type: 'text', text: text.trim() }] })
  }

  const processTypeQueue = React.useCallback(() => {
    if (typeQueueRef.current.length === 0 || !editor) return
    // Insert the whole chunk in one call: char-by-char insertContent drops
    // whitespace-only strings (TipTap parses them as HTML), which glued
    // dictated words together. Appending at the document end (instead of
    // focus('end') + insert) also leaves the caret alone if the user is
    // typing elsewhere mid-transcription.
    const text = typeQueueRef.current.splice(0).join("")
    const literal = text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
    editor.commands.insertContentAt(editor.state.doc.content.size, literal, {
      parseOptions: { preserveWhitespace: 'full' },
    })
  }, [editor])

  const handleTranscript = React.useCallback((text: string) => {
    if (!editor || !text.trim()) return
    const isEmpty = editor.getText().trim().length === 0
    const textToInsert = isEmpty ? text : ' ' + text
    
    typeQueueRef.current.push(textToInsert)
    processTypeQueue()
  }, [editor, processTypeQueue])

  const wordCount = liveWords
  const writingStarted = wordCount >= 20 || !!feedbackData
  const readableWidth = preferences?.readable_width !== false
  const dailyGoal = Number(preferences?.targets?.daily_words) || 200

  return (
    <div className={zenMode
      ? "fixed inset-0 z-[100] bg-background flex flex-col pt-6 px-4 lg:px-0 overflow-hidden"
      : "flex flex-col h-full w-full pt-6"
    }>
      {/* The date always reads in full: the control cluster wraps onto its own line when the two do not fit side by side. */}
      <div className={`flex flex-wrap gap-x-6 gap-y-3 justify-between items-center px-2 lg:px-6 relative z-30 ${zenMode ? "mb-6 max-w-3xl mx-auto w-full" : "mb-10"}`}>
        <div className="flex items-center gap-3 flex-shrink-0">
          <h1 className="text-2xl sm:text-3xl font-serif font-bold tracking-tight text-gray-900 dark:text-gray-100 whitespace-nowrap">
            {new Date(day + 'T00:00:00').toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })}
          </h1>
          {isBackdate && (
            <span className="flex items-center gap-2 flex-shrink-0">
              <span className="px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20 text-[10px] font-bold uppercase tracking-wider">
                Backfill
              </span>
              <Link href="/" className="text-xs font-medium text-primary hover:underline whitespace-nowrap">→ Today</Link>
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2 md:gap-3 ml-auto fade-in">
          {preferences?.enable_deletion && currentEntryId && (
            <button
              onClick={handleDelete}
              className="p-2 min-w-[44px] min-h-[44px] flex items-center justify-center rounded-full hover:bg-red-500/10 text-gray-400 hover:text-red-500 transition-colors cursor-pointer group"
              title="Delete Current Entry"
              aria-label="Delete current entry"
            >
              <Trash className="w-4 h-4" />
            </button>
          )}
          <TemplatePicker
            onInsert={(html) => {
              if (!editor || loading) return
              editor.commands.insertContentAt(editor.state.doc.content.size, html)
              editor.commands.focus('end')
              setShowIntentions(false)
            }}
            programDay={isBackdate ? null : programDay}
            onProgramInsert={markProgramDay}
          />
          <button
            onClick={() => setZenMode(z => !z)}
            className="p-2 min-w-[44px] min-h-[44px] flex items-center justify-center rounded-full hover:bg-black/5 dark:hover:bg-white/5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 transition-colors cursor-pointer"
            title={zenMode ? "Exit focus mode (Esc)" : "Focus mode — hide everything but your writing"}
            aria-label={zenMode ? "Exit focus mode" : "Enter focus mode"}
            aria-pressed={zenMode}
          >
            {zenMode ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
          </button>
          {/* Voice recorder — only shown when STT_BASE_URL is configured */}
          {sttEnabled && (
            <VoiceRecorder
              onTranscript={handleTranscript}
              onRecordingChange={setIsVoiceRecording}
              disabled={!isOnline || loading}
              modelName={sttModel}
            />
          )}
          {!preferences?.hide_word_target ? (
            <WritingGoalChip wordCount={wordCount} goal={dailyGoal} streak={streakInfo.streak} wroteToday={streakInfo.wroteToday || wordCount > 0} />
          ) : (
            <span className="text-sm text-gray-400 font-mono tracking-wide">{wordCount} words</span>
          )}
          {otherDays.count > 0 && (
            <span className="text-xs font-semibold text-orange-500 bg-orange-500/10 border border-orange-500/20 px-3 py-1 rounded-full whitespace-nowrap">
              {otherDays.count} draft{otherDays.count > 1 ? 's' : ''} queued
            </span>
          )}
          <SaveStatus
            state={otherDays.unstored ? { status: "failed", stored: false } : saveState}
            onRetry={() => {
              const saver = openDayRef.current?.saver()
              if (saver?.isDirty()) void saver.flush()
              void savers.retry()
            }}
          />
        </div>
      </div>
      
      {!zenMode && !isBackdate && prefsLoaded && arrivalMood === null && wordCount < 15 && !feedbackData && (
        <MoodCheckin onCheckin={setArrivalMood} />
      )}

      {/* Prompts and memories step aside once writing is under way, so the page reads as a blank page, not a dashboard. */}
      {!zenMode && !isBackdate && (writingStarted && !widgetsPinned ? (
        <div className="px-2 lg:px-6 mb-4">
          <button onClick={() => setWidgetsPinned(true)} className="text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 transition-colors cursor-pointer">
            Show prompts and memories
          </button>
        </div>
      ) : (
        <>
          <DecisionNudge />

          <OnThisDay />

          <EchoesWidget />

          <MorningIntentions isVisible={showIntentions} onSelect={handleSelectIntention} />
        </>
      ))}

      {!zenMode && !isBackdate && (
        <>
          <LoopNudge score={loopScore} wordCount={wordCount} hidden={!!preferences?.hide_calm_reset || resetDoneToday} onStart={() => setNudgeResetOpen(true)} />
          <ThreeMinuteReset open={nudgeResetOpen} source="entry" onClose={() => setNudgeResetOpen(false)} onCompleted={() => setResetDoneToday(true)} onAppendToEntry={handleAppendToEntry} />
        </>
      )}

      <div className={`flex-1 relative overflow-hidden group ${zenMode || readableWidth ? "max-w-3xl mx-auto w-full min-h-0" : ""}`}>
        <div ref={scrollRef} className={`w-full h-full bg-transparent ${preferences?.typography === 'sans' ? 'font-sans' : 'font-serif'} text-lg leading-loose text-gray-800 dark:text-gray-200 px-2 lg:px-6 pt-4 pb-[300px] custom-scrollbar overflow-y-auto scroll-smooth scroll-pb-[200px]`}>
          <EditorContent editor={editor} />
        </div>
        {stuck && wordCount > 0 && wordCount < dailyGoal && !feedbackData && !zenMode && !isBackdate && !widgetsPinned && (
          <button
            onClick={() => { setWidgetsPinned(true); setShowIntentions(true); setStuck(false); window.scrollTo({ top: 0, behavior: "smooth" }) }}
            className="absolute bottom-6 left-4 lg:left-8 z-10 px-3 py-1.5 rounded-full bg-white/80 dark:bg-black/50 backdrop-blur border border-black/10 dark:border-white/10 text-xs text-gray-600 dark:text-gray-300 hover:text-primary hover:border-primary/40 transition-colors cursor-pointer fade-in"
          >
            Stuck? Try a prompt
          </button>
        )}
        {/* Subtle gradient overlay to fade text at bottom elegantly */}
        <div className="absolute bottom-0 left-0 right-0 h-16 bg-gradient-to-t from-background to-transparent pointer-events-none"></div>
      </div>

      {/* Save & Reflect FAB — AI reflection only applies to today's entry */}
      {isBackdate && (
        <p className="text-center text-xs text-gray-400 pb-3 px-6">
          Autosaves as you write. AI reflection runs on today's entry only.
        </p>
      )}
      {!isBackdate && <div className={`absolute ${zenMode ? "bottom-8" : "bottom-24 md:bottom-8"} right-6 lg:right-10 z-50`} suppressHydrationWarning>
         <button 
           onClick={handleSaveAndReflect}
           disabled={!editor || isProcessing || wordCount < 3}
           suppressHydrationWarning
           className={`shadow-[0_8px_30px_rgba(139,92,246,0.4)] ring-4 ${
             isVoiceRecording
               ? 'ring-red-500/40 shadow-[0_8px_30px_rgba(239,68,68,0.35)]'
               : 'ring-primary/20'
           } bg-gradient-to-br from-primary to-violet-600 text-white border border-white/20 flex items-center justify-center cursor-pointer group disabled:opacity-40 disabled:cursor-not-allowed hover:-translate-y-1 active:scale-95 transition-all duration-300 ease-out h-[56px] rounded-full overflow-hidden ${isProcessing ? 'w-[220px]' : 'w-[56px] hover:w-[200px]'}`}
         >
           {isProcessing ? (
             <ReflectingIndicator
               compact
               messages={processStage === "Saving entry..." ? ["Saving your words…"] : REFLECTING_MESSAGES}
               className="px-4 font-bold text-sm tracking-wide"
             />
           ) : (
             <>
               <CheckCircle2 className="w-6 h-6 flex-shrink-0 group-hover:scale-110 transition-transform drop-shadow-md" />
               <span className="font-bold whitespace-nowrap max-w-0 group-hover:max-w-[150px] group-hover:ml-2 group-hover:pr-3 opacity-0 group-hover:opacity-100 transition-all duration-300 ease-out text-sm tracking-wide flex-shrink-0 overflow-hidden">
                  Save & Reflect
               </span>
             </>
           )}
         </button>
      </div>}

      {notice && (
        <div role="status" className="mb-6 mx-2 lg:mx-6 p-4 pr-20 bg-amber-50 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-500/20 rounded-xl flex items-start justify-between fade-in shadow-sm">
          <span className="text-amber-700 dark:text-amber-400 text-sm font-medium">{NOTICES[notice]}</span>
          <button
            onClick={() => setNotice(null)}
            className="ml-4 text-amber-600/70 hover:text-amber-700 dark:hover:text-amber-300 transition-colors cursor-pointer text-lg leading-none"
            title="Dismiss"
            aria-label="Dismiss"
          >
            &times;
          </button>
        </div>
      )}

      {aiError && (
        <div className="mb-6 mx-2 lg:mx-6 p-4 bg-red-50 dark:bg-red-500/10 border border-red-200 dark:border-red-500/20 rounded-xl flex items-start justify-between fade-in shadow-sm">
          <div className="flex items-center text-red-600 dark:text-red-400 text-sm font-medium">
            <span className="mr-2">⚠️</span>
            <span>{aiError}</span>
          </div>
          <button 
            onClick={() => setAiError(null)} 
            className="ml-4 text-red-500/70 hover:text-red-600 dark:hover:text-red-400 transition-colors cursor-pointer text-lg leading-none"
            title="Dismiss Error"
          >
            &times;
          </button>
        </div>
      )}

      <FeedbackDashboard
        feedback={feedbackData}
        preferences={preferences}
        onClose={() => setFeedbackData(null)}
        arrivalMood={arrivalMood}
        onInsertTemplate={insertTemplateByKey}
        onAppendToEntry={handleAppendToEntry}
        onResetCompleted={() => setResetDoneToday(true)}
      />

      {showDeleteModal && (
        <DeleteConfirmationModal
          entry={{ 
            id: currentEntryId || "", 
            date: day
          }}
          onCancel={() => setShowDeleteModal(false)}
          onConfirm={confirmDelete}
        />
      )}
    </div>
  )
}

