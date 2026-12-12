// Demo content for the mockup. Every text here is an EXAMPLE, not legal advice.
// In the real product these answers come from the API (POST /ask), and every
// passage must come from the JORADP collection (2020–2026).

export const TOPICS = [
  {
    id: "trial",
    match: /essai|تجربة|تجريبي|تجريبية/i,
    q: { fr: "Combien de temps peut durer une période d'essai ?", ar: "كم يمكن أن تدوم الفترة التجريبية؟" },
    summary: {
      fr: "C'est la convention collective qui fixe la durée, sans dépasser la limite prévue par la loi.",
      ar: "الاتفاقية الجماعية هي التي تحدد المدة، دون تجاوز الحد الذي يضعه القانون."
    },
    details: [
      { p: "17", fr: "Un nouvel employé peut avoir une période d'essai.", ar: "يمكن أن يخضع العامل الجديد لفترة تجريبية." },
      { p: "18", fr: "Sa durée dépend du poste et de la convention collective.", ar: "تتوقف مدتها على المنصب والاتفاقية الجماعية." },
      { p: "19", fr: "Pendant l'essai, il a les mêmes droits que les autres salariés.", ar: "للعامل أثناء التجربة نفس حقوق باقي العمال." }
    ],
    passages: {
      "17": { fr: "Le travailleur nouvellement recruté peut être soumis à une période d'essai.", ar: "يمكن أن يخضع العامل الجديد لفترة تجريبية." },
      "18": { fr: "La durée de la période d'essai est fixée par la convention collective, dans les limites prévues par la présente loi, selon la qualification du poste.", ar: "تحدد مدة الفترة التجريبية بموجب الاتفاقية الجماعية، ضمن الحدود المنصوص عليها في هذا القانون، حسب تأهيل المنصب." },
      "19": { fr: "Durant la période d'essai, le travailleur a les mêmes droits et obligations que les travailleurs occupant des postes similaires.", ar: "خلال الفترة التجريبية، للعامل نفس الحقوق والواجبات التي يخضع لها العمال الذين يشغلون مناصب مماثلة." }
    }
  },
  {
    id: "sarl",
    match: /sarl|société|شركة|إنشاء/i,
    q: { fr: "Comment créer une SARL ?", ar: "كيف أنشئ شركة ذات مسؤولية محدودة؟" },
    summary: {
      fr: "Une SARL se crée avec des statuts écrits et un capital minimum, puis une immatriculation.",
      ar: "تُنشأ الشركة ذات المسؤولية المحدودة بقانون أساسي مكتوب ورأس مال أدنى، ثم بالتسجيل."
    },
    details: [
      { p: "3", fr: "Les associés rédigent des statuts écrits.", ar: "يحرر الشركاء قانونًا أساسيًا مكتوبًا." },
      { p: "5", fr: "La société doit être immatriculée au registre du commerce.", ar: "يجب تسجيل الشركة في السجل التجاري." }
    ],
    passages: {
      "3": { fr: "La société est constituée par un contrat écrit, appelé statuts, signé par ses associés.", ar: "تتأسس الشركة بعقد مكتوب يسمى القانون الأساسي يوقعه شركاؤها." },
      "5": { fr: "Toute société doit être immatriculée au registre du commerce avant son exercice.", ar: "يجب تسجيل كل شركة في السجل التجاري قبل مزاولة نشاطها." }
    }
  },
  {
    id: "conges",
    match: /cong|عطل/i,
    q: { fr: "Combien de jours de congé payé ai-je ?", ar: "كم يوم عطلة مدفوعة الأجر لي؟" },
    summary: {
      fr: "Le congé annuel payé s'acquiert chaque mois de travail effectif.",
      ar: "تكتسب العطلة السنوية المدفوعة الأجر عن كل شهر عمل فعلي."
    },
    details: [
      { p: "33", fr: "Le congé annuel est acquis après chaque mois de travail.", ar: "تكتسب العطلة السنوية عن كل شهر عمل." },
      { p: "34", fr: "Il ne peut pas être remplacé par de l'argent pendant le contrat.", ar: "لا يمكن استبدالها بتعويض نقدي خلال مدة العقد." }
    ],
    passages: {
      "33": { fr: "Le travailleur acquiert un droit au congé annuel rémunéré pour chaque mois de travail effectif.", ar: "يكتسب العامل حقًا في عطلة سنوية مدفوعة الأجر عن كل شهر عمل فعلي." },
      "34": { fr: "Le congé annuel ne peut être remplacé par une indemnité pendant la durée du contrat.", ar: "لا يمكن استبدال العطلة السنوية بتعويض خلال مدة العقد." }
    }
  },
  {
    id: "bail",
    match: /bail|loyer|louer|إيجار|كراء|كرا/i,
    q: { fr: "Comment louer un appartement ?", ar: "كيف أكري شقة؟" },
    summary: {
      fr: "Le bail doit être écrit, et le loyer est payé à la date fixée dans le contrat.",
      ar: "يجب أن يكون عقد الكراء مكتوبًا، ويُدفع الكراء في الموعد المحدد بالعقد."
    },
    details: [
      { p: "4", fr: "Le bail doit être écrit.", ar: "يجب أن يكون عقد الكراء مكتوبًا." },
      { p: "9", fr: "Le loyer est payé à l'échéance fixée dans le bail.", ar: "يُدفع الكراء في الأجل المحدد بالعقد." }
    ],
    passages: {
      "4": { fr: "Le contrat de location est établi par écrit.", ar: "يُحرر عقد الكراء كتابةً." },
      "9": { fr: "Le loyer est payable à la date convenue entre les parties.", ar: "يُدفع الكراء في التاريخ المتفق عليه بين الطرفين." }
    }
  }
];

// Passages shown when a reference is opened (checks and drafts). Demo texts only.
export const PASSAGES = {
  "9": { fr: "L'employeur engage le salarié par un contrat écrit, précisant l'emploi occupé.", ar: "يوظّف صاحب العمل الأجير بعقد مكتوب يحدد الوظيفة المشغولة." },
  "12": { fr: "Le contrat de travail à durée déterminée précise sa durée et le motif qui le justifie.", ar: "يحدد عقد العمل محدد المدة مدته والسبب الذي يبرره." },
  "18": { fr: "La durée de la période d'essai ne peut dépasser la limite fixée par la loi, selon la qualification du poste.", ar: "لا يجوز أن تتجاوز مدة الفترة التجريبية الحد الذي يحدده القانون حسب تأهيل المنصب." },
  "21": { fr: "Le salaire est fixé par écrit dans le contrat et versé périodiquement, au moins une fois par mois.", ar: "يحدد الأجر كتابةً في العقد ويُدفع دوريًا، مرة واحدة على الأقل في الشهر." }
};

export function matchTopic(text) {
  if (!text) return null;
  return TOPICS.find((t) => t.match.test(text)) || null;
}

// Contract demo: the text each clause becomes once a fix is accepted.
export const FIXED_TEXT = {
  fr: { 2: "La durée du contrat est de six (6) mois.", 3: "La période d'essai est de deux (2) mois." },
  ar: { 2: "مدة العقد ستة (6) أشهر.", 3: "مدة الفترة التجريبية شهران (2)." }
};

// Draft: build the articles from the two answers. Missing answers stay as [brackets].
export function buildDraft(lang, a1, a2) {
  const fr = lang === "fr";
  const durFr = { "3": "trois (3) mois", "6": "six (6) mois", "12": "douze (12) mois" };
  const durAr = { "3": "ثلاثة (3) أشهر", "6": "ستة (6) أشهر", "12": "اثنا عشر (12) شهرًا" };
  const dur = a1 ? (fr ? durFr[a1] : durAr[a1]) : (fr ? "[durée à compléter]" : "[المدة لم تُحدد]");
  let essai;
  if (a2 === "none") essai = fr ? "Aucune période d'essai n'est prévue." : "لا توجد فترة تجريبية.";
  else if (a2 === "cc") essai = fr ? "La période d'essai est fixée selon la convention collective applicable." : "تحدد الفترة التجريبية حسب الاتفاقية الجماعية المطبقة.";
  else essai = fr ? "[période d'essai à compléter]" : "[الفترة التجريبية لم تُحدد]";
  if (fr) {
    return [
      { label: "Article 1 · Objet", text: "L'employeur engage le salarié en qualité d'assistant administratif.", ref: "art. 9" },
      { label: "Article 2 · Durée", text: a1 ? `Le présent contrat est conclu pour une durée de ${dur}.` : "Le présent contrat est conclu pour une durée de [durée à compléter].", ref: "art. 12" },
      { label: "Article 3 · Période d'essai", text: essai, ref: "art. 18" },
      { label: "Article 4 · Rémunération", text: "Le salaire mensuel brut est de [montant à compléter] DA, versé à la fin de chaque mois.", ref: "art. 21" }
    ];
  }
  return [
    { label: "المادة 1 · الموضوع", text: "يوظّف صاحب العمل الأجير بصفة مساعد إداري.", ref: "المادة 9" },
    { label: "المادة 2 · المدة", text: a1 ? `يُبرم هذا العقد لمدة ${dur}.` : "يُبرم هذا العقد لمدة [المدة لم تُحدد].", ref: "المادة 12" },
    { label: "المادة 3 · الفترة التجريبية", text: essai, ref: "المادة 18" },
    { label: "المادة 4 · الأجر", text: "يبلغ الأجر الشهري الإجمالي [المبلغ لم يُحدد] دينارًا، ويُدفع في نهاية كل شهر.", ref: "المادة 21" }
  ];
}
