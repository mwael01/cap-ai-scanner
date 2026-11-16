"""Authored synthetic STEM rubric drafts, NOT teacher-validated gold labels.

Each criterion awards one point for one claim. The three alternative phrasings
and explicit misconception support compositional, auditable label generation.
"""

# Authored dataset prose is kept on one line per utterance for reviewability.
# ruff: noqa: E501

from dataclasses import dataclass


@dataclass(frozen=True)
class Criterion:
    concept: str
    paraphrases: tuple[str, str, str]
    misconception: str


@dataclass(frozen=True)
class Topic:
    id: str
    subject: str
    question: str
    criteria: tuple[Criterion, Criterion, Criterion]


def c(concept: str, a: str, b: str, d: str, wrong: str) -> Criterion:
    return Criterion(concept, (a, b, d), wrong)


CATALOG = (
    Topic(
        "physics-force",
        "Physics",
        "State Newton's second law and its SI units.",
        (
            c(
                "force law",
                "Net force equals mass times acceleration.",
                "The resultant force is the product of mass and acceleration.",
                "F = m * a describes net force.",
                "Net force equals mass divided by acceleration.",
            ),
            c(
                "force unit",
                "Force is measured in newtons.",
                "The SI unit of force is the newton.",
                "A force value can be expressed in N.",
                "The SI unit of force is the joule.",
            ),
            c(
                "acceleration unit",
                "Acceleration is measured in metres per second squared.",
                "The SI unit of acceleration is m/s^2.",
                "Acceleration has units of metres divided by seconds squared.",
                "Acceleration is measured in kilograms.",
            ),
        ),
    ),
    Topic(
        "physics-ohm",
        "Physics",
        "State Ohm's law for an ohmic resistor and the units of voltage and current.",
        (
            c(
                "Ohm law",
                "Voltage equals current times resistance.",
                "For an ohmic resistor, V = I * R.",
                "The potential difference is the product of current and resistance.",
                "Voltage equals current divided by resistance.",
            ),
            c(
                "voltage unit",
                "Voltage is measured in volts.",
                "The SI unit of potential difference is the volt.",
                "V denotes the unit volt for voltage.",
                "Voltage is measured in amperes.",
            ),
            c(
                "current unit",
                "Current is measured in amperes.",
                "The SI unit of electric current is the ampere.",
                "Current can be expressed in amps.",
                "Current is measured in ohms.",
            ),
        ),
    ),
    Topic(
        "physics-density",
        "Physics",
        "Define density, its SI unit, and the effect of increasing mass at constant volume.",
        (
            c(
                "density formula",
                "Density equals mass divided by volume.",
                "Density is the mass per unit volume.",
                "The density formula is rho = m / V.",
                "Density equals volume divided by mass.",
            ),
            c(
                "density unit",
                "The SI unit of density is kg/m^3.",
                "Density is measured in kilograms per cubic metre.",
                "Kilograms divided by cubic metres gives the SI density unit.",
                "Density is measured in newtons.",
            ),
            c(
                "mass effect",
                "Increasing mass at fixed volume increases density.",
                "At constant volume, more mass means greater density.",
                "Density rises when mass rises without a volume change.",
                "At fixed volume, increasing mass decreases density.",
            ),
        ),
    ),
    Topic(
        "physics-kinetic",
        "Physics",
        "Describe the kinetic energy formula and its dependence on mass and speed.",
        (
            c(
                "kinetic formula",
                "Kinetic energy equals one half times mass times speed squared.",
                "The kinetic energy formula is KE = 0.5 * m * v^2.",
                "Multiply mass by the square of speed and divide by two to find kinetic energy.",
                "Kinetic energy equals mass divided by speed.",
            ),
            c(
                "mass dependence",
                "At fixed speed, doubling mass doubles kinetic energy.",
                "Kinetic energy is directly proportional to mass when speed is constant.",
                "Twice the mass gives twice the kinetic energy at the same speed.",
                "At fixed speed, doubling mass halves kinetic energy.",
            ),
            c(
                "speed dependence",
                "At fixed mass, doubling speed quadruples kinetic energy.",
                "Kinetic energy is proportional to speed squared at constant mass.",
                "Twice the speed produces four times the kinetic energy for the same mass.",
                "At fixed mass, doubling speed only doubles kinetic energy.",
            ),
        ),
    ),
    Topic(
        "physics-series",
        "Physics",
        "Describe current, resistance, and voltage in a simple series resistor circuit.",
        (
            c(
                "series current",
                "The current is the same through every series resistor.",
                "All components in a single series path carry equal current.",
                "Current does not split between components in a series circuit.",
                "Current splits into independent branches in a series circuit.",
            ),
            c(
                "series resistance",
                "The total series resistance is the sum of the resistances.",
                "Add the resistor values to find equivalent series resistance.",
                "For series resistors, R_total = R1 + R2.",
                "Series resistance is the product of all resistor values.",
            ),
            c(
                "voltage sum",
                "The supply voltage equals the sum of the resistor voltage drops.",
                "Voltage drops across series resistors add to the source voltage.",
                "Adding all series potential drops gives the total applied voltage.",
                "Every series resistor always has the full supply voltage.",
            ),
        ),
    ),
    Topic(
        "physics-conduction",
        "Physics",
        "Explain thermal conduction and why metals often conduct heat well.",
        (
            c(
                "temperature direction",
                "Heat flows from a hotter region to a colder region.",
                "Thermal energy transfers down a temperature difference.",
                "Conduction transfers heat from high temperature toward low temperature.",
                "Heat spontaneously flows from cold to hot without energy input.",
            ),
            c(
                "particle transfer",
                "Neighbouring particles transfer energy through interactions.",
                "Energy passes between nearby particles in the material.",
                "Particle collisions and vibrations transfer thermal energy.",
                "Conduction requires the whole solid to flow like a liquid.",
            ),
            c(
                "metal electrons",
                "Mobile electrons help carry heat through metals.",
                "Free electrons contribute to thermal conduction in a metal.",
                "Delocalized electrons transfer thermal energy within metals.",
                "Metals conduct heat only because all their electrons are immobile.",
            ),
        ),
    ),
    Topic(
        "chemistry-atom",
        "Chemistry",
        "Describe the nucleus, electrons, and charge balance of a neutral atom.",
        (
            c(
                "nucleus",
                "Protons and neutrons are located in the nucleus.",
                "The nucleus contains protons and neutrons.",
                "The central nucleus holds the atom's protons and neutrons.",
                "Electrons and only electrons form the nucleus.",
            ),
            c(
                "electron location",
                "Electrons occupy regions outside the nucleus.",
                "The electron cloud surrounds the nucleus.",
                "Electrons are found around the central nucleus.",
                "All electrons are located inside the nucleus.",
            ),
            c(
                "neutrality",
                "A neutral atom has equal numbers of protons and electrons.",
                "Equal positive and negative charges make the atom neutral.",
                "Proton count equals electron count in an electrically neutral atom.",
                "A neutral atom has more protons than electrons.",
            ),
        ),
    ),
    Topic(
        "chemistry-ionic",
        "Chemistry",
        "Explain electron transfer and attraction when an ionic bond forms.",
        (
            c(
                "electron transfer",
                "An electron is transferred from one atom to another.",
                "Ionic bond formation involves transfer of electrons between atoms.",
                "One atom loses electrons while another gains electrons.",
                "Ionic bonding always involves sharing electrons equally.",
            ),
            c(
                "ion charges",
                "Electron loss forms a positive ion and gain forms a negative ion.",
                "A cation is positive and an anion is negative.",
                "Losing electrons creates a cation while gaining them creates an anion.",
                "Losing electrons always creates a negative ion.",
            ),
            c(
                "attraction",
                "Oppositely charged ions attract electrostatically.",
                "Electrostatic attraction holds positive and negative ions together.",
                "Ionic bonding is attraction between ions with opposite charges.",
                "Positive and negative ions repel each other to make an ionic bond.",
            ),
        ),
    ),
    Topic(
        "chemistry-water",
        "Chemistry",
        "Describe the bonds and composition of a water molecule.",
        (
            c(
                "shared electrons",
                "Oxygen and hydrogen share electrons in covalent bonds.",
                "The O-H bonds involve shared electron pairs.",
                "Water contains covalent bonds formed by sharing electrons.",
                "Water's O-H bonds form only by complete electron transfer.",
            ),
            c(
                "atom counts",
                "One oxygen atom is bonded to two hydrogen atoms.",
                "A water molecule contains two hydrogen atoms and one oxygen atom.",
                "Two hydrogen atoms attach to a single oxygen atom in water.",
                "A water molecule contains two oxygen atoms and one hydrogen atom.",
            ),
            c(
                "water formula",
                "The chemical formula of water is H2O.",
                "H2O represents a water molecule.",
                "Water is written as H2O in chemical notation.",
                "The chemical formula of water is CO2.",
            ),
        ),
    ),
    Topic(
        "chemistry-conservation",
        "Chemistry",
        "Explain conservation of mass during a chemical reaction in a closed system.",
        (
            c(
                "mass conserved",
                "The total mass stays the same in the closed system.",
                "Mass before the reaction equals mass after the reaction.",
                "A closed chemical reaction conserves total mass.",
                "A closed chemical reaction always destroys half the mass.",
            ),
            c(
                "atom rearrangement",
                "Atoms are rearranged into new substances.",
                "Chemical reactions change the arrangement of atoms.",
                "Reactant atoms combine differently to form products.",
                "Chemical reactions never change how atoms are arranged.",
            ),
            c(
                "atom conservation",
                "Atoms are not created or destroyed in an ordinary chemical reaction.",
                "Each element has the same number of atoms before and after reaction.",
                "Ordinary chemical reactions preserve the atoms of each element.",
                "Ordinary chemical reactions create new atoms from nothing.",
            ),
        ),
    ),
    Topic(
        "chemistry-acids",
        "Chemistry",
        "Describe the pH, hydrogen ions, and litmus behavior of an acidic aqueous solution.",
        (
            c(
                "acid pH",
                "An acidic aqueous solution has pH below 7.",
                "Acidic solutions have a pH less than seven.",
                "A pH under seven indicates an acidic aqueous solution.",
                "Every acidic solution has pH above 7.",
            ),
            c(
                "hydrogen ions",
                "Adding an acid increases hydrogen ion concentration in water.",
                "Acids increase the concentration of H+ in aqueous solution.",
                "An acid in water raises the hydrogen ion concentration.",
                "Acids always remove every hydrogen ion from water.",
            ),
            c(
                "litmus",
                "An acid turns blue litmus red.",
                "Blue litmus paper becomes red in an acidic solution.",
                "Acidic solutions change blue litmus to red.",
                "An acid always turns red litmus blue.",
            ),
        ),
    ),
    Topic(
        "chemistry-rate",
        "Chemistry",
        "Explain how temperature, catalysts, and solid surface area can affect reaction rate.",
        (
            c(
                "temperature",
                "Higher temperature usually increases collision frequency and energy.",
                "Heating generally makes reacting particles collide more often and energetically.",
                "Raising temperature can speed reactions through more energetic collisions.",
                "Heating always stops all particle collisions.",
            ),
            c(
                "catalyst",
                "A catalyst provides a pathway with lower activation energy.",
                "Catalysts speed a reaction by lowering its activation barrier.",
                "An alternative pathway with lower activation energy explains catalysis.",
                "A catalyst speeds a reaction by raising activation energy.",
            ),
            c(
                "surface area",
                "Greater solid surface area exposes more particles for collisions.",
                "Breaking a solid into smaller pieces increases exposed reaction sites.",
                "More exposed solid surface can increase collisions with reactants.",
                "Powdering a solid always removes all exposed reaction sites.",
            ),
        ),
    ),
    Topic(
        "biology-photosynthesis",
        "Biology",
        "State the energy source, reactants, and products of oxygenic photosynthesis in plants.",
        (
            c(
                "light energy",
                "Plants use light energy for photosynthesis.",
                "Sunlight provides energy for photosynthesis in plants.",
                "Light powers the photosynthetic process.",
                "Photosynthesis in plants never uses light energy.",
            ),
            c(
                "reactants",
                "Carbon dioxide and water are reactants of photosynthesis.",
                "Plants take in CO2 and water for photosynthesis.",
                "The starting materials include water and carbon dioxide.",
                "Photosynthesis starts by consuming only glucose and oxygen.",
            ),
            c(
                "products",
                "Photosynthesis produces glucose and releases oxygen.",
                "Glucose and oxygen are products of plant photosynthesis.",
                "Plants make sugar and release oxygen through photosynthesis.",
                "Photosynthesis always destroys glucose and consumes oxygen as its products.",
            ),
        ),
    ),
    Topic(
        "biology-respiration",
        "Biology",
        "Describe the reactants, waste products, and usable energy of aerobic cellular respiration.",
        (
            c(
                "respiration reactants",
                "Aerobic respiration uses glucose and oxygen.",
                "Glucose reacts with oxygen during aerobic respiration.",
                "The starting materials include sugar and oxygen.",
                "Aerobic respiration never requires oxygen.",
            ),
            c(
                "respiration products",
                "Carbon dioxide and water are produced.",
                "Aerobic respiration releases CO2 and forms water.",
                "Its waste products include water and carbon dioxide.",
                "Aerobic respiration only releases solid sodium chloride.",
            ),
            c(
                "ATP",
                "Energy released from glucose is used to produce ATP.",
                "Cells capture usable energy from respiration in ATP.",
                "ATP production supplies energy for cellular processes.",
                "Respiration never supplies usable energy to cells.",
            ),
        ),
    ),
    Topic(
        "biology-dna",
        "Biology",
        "Describe DNA structure, base pairing, and how it stores genetic information.",
        (
            c(
                "double helix",
                "DNA commonly has a double helix structure.",
                "Two strands form the DNA double helix.",
                "The usual DNA structure is a twisted pair of strands.",
                "DNA is always a single straight chain of amino acids.",
            ),
            c(
                "base pairs",
                "A pairs with T and G pairs with C in DNA.",
                "DNA base pairing joins adenine with thymine and guanine with cytosine.",
                "Complementary DNA bases are A-T and G-C.",
                "In DNA, adenine always pairs with cytosine.",
            ),
            c(
                "sequence information",
                "Genetic information is encoded in the sequence of DNA bases.",
                "The order of nucleotide bases carries genetic instructions.",
                "DNA stores information through its base sequence.",
                "The base sequence carries no genetic information.",
            ),
        ),
    ),
    Topic(
        "biology-osmosis",
        "Biology",
        "Define osmosis and state its net direction and energy requirement.",
        (
            c(
                "water membrane",
                "Osmosis is water movement across a selectively permeable membrane.",
                "Water passes through a partially permeable membrane during osmosis.",
                "A selective membrane permits the osmotic movement of water.",
                "Osmosis is only the movement of solid particles through metal.",
            ),
            c(
                "osmotic direction",
                "Net water movement is from a more dilute to a more concentrated solution.",
                "Water tends to move toward the side with higher solute concentration.",
                "Osmotic water flow goes from lower solute to higher solute concentration.",
                "Net osmosis always moves water toward lower solute concentration.",
            ),
            c(
                "passive transport",
                "Osmosis is passive and does not require ATP.",
                "Cells do not directly spend ATP to drive osmosis.",
                "Osmotic transport occurs without direct cellular energy input.",
                "Osmosis always requires ATP-powered water pumps.",
            ),
        ),
    ),
    Topic(
        "biology-enzymes",
        "Biology",
        "Describe enzyme catalysis, substrate specificity, and the effect of excessive heat.",
        (
            c(
                "enzyme catalyst",
                "Enzymes are biological catalysts that lower activation energy.",
                "Enzymes speed reactions by reducing their activation barrier.",
                "Biological catalysts called enzymes provide lower-energy reaction pathways.",
                "Enzymes work only by increasing activation energy.",
            ),
            c(
                "active site",
                "An enzyme's active site is suited to specific substrates.",
                "Substrate specificity depends on the enzyme active site.",
                "The shape and chemistry of an active site affect substrate binding.",
                "Every enzyme binds every substrate equally well.",
            ),
            c(
                "denaturation",
                "Excessive heat can denature an enzyme and reduce activity.",
                "High temperatures can change an enzyme's structure and impair catalysis.",
                "Too much heating may damage the enzyme's functional shape.",
                "Unlimited heating always preserves every enzyme's shape.",
            ),
        ),
    ),
    Topic(
        "biology-selection",
        "Biology",
        "Explain how natural selection changes a population over generations.",
        (
            c(
                "variation",
                "Individuals in a population have genetic variation.",
                "Members of a population can differ in heritable traits.",
                "A population contains inherited differences between individuals.",
                "All members of every population are genetically identical.",
            ),
            c(
                "reproductive advantage",
                "Beneficial heritable traits can increase reproductive success.",
                "Individuals with advantageous inherited traits may leave more offspring.",
                "A useful inherited trait can help its carriers reproduce more successfully.",
                "Natural selection always prevents advantageous traits from being inherited.",
            ),
            c(
                "generational change",
                "Trait frequencies can change over many generations.",
                "Natural selection can alter a population across successive generations.",
                "Inherited traits associated with reproductive success can become more common.",
                "Natural selection instantly changes every individual's genes by intention.",
            ),
        ),
    ),
    Topic(
        "math-pythagoras",
        "Mathematics",
        "State the Pythagorean theorem, its triangle condition, and the meaning of the hypotenuse.",
        (
            c(
                "right triangle",
                "The Pythagorean theorem applies to right triangles.",
                "A triangle must contain a right angle for this theorem.",
                "The usual Pythagorean relation is for a right-angled triangle.",
                "The same Pythagorean relation applies to every triangle without conditions.",
            ),
            c(
                "square relation",
                "The side lengths satisfy a^2 + b^2 = c^2.",
                "The squares of the two legs add to the square of the hypotenuse.",
                "Squaring each leg and adding gives the hypotenuse squared.",
                "The side lengths always satisfy a + b = c.",
            ),
            c(
                "hypotenuse",
                "The hypotenuse is opposite the right angle.",
                "The side across from the ninety-degree angle is the hypotenuse.",
                "In a right triangle, c is the side facing the right angle.",
                "The hypotenuse is the angle itself rather than a side.",
            ),
        ),
    ),
    Topic(
        "math-slope",
        "Mathematics",
        "Define line slope and give the slopes of horizontal and vertical lines.",
        (
            c(
                "slope ratio",
                "Slope equals change in y divided by change in x.",
                "The slope is rise over run.",
                "For two points, m = (y2-y1) / (x2-x1) when the denominator is nonzero.",
                "Slope is always change in x divided by change in y.",
            ),
            c(
                "horizontal slope",
                "A horizontal line has zero slope.",
                "There is no rise along a horizontal line, so its slope is 0.",
                "The slope of a horizontal line equals zero.",
                "A horizontal line always has infinite slope.",
            ),
            c(
                "vertical slope",
                "A vertical line has undefined slope.",
                "Vertical slope is undefined because the horizontal change is zero.",
                "A vertical line's rise-over-run expression involves division by zero.",
                "Every vertical line has slope zero.",
            ),
        ),
    ),
    Topic(
        "math-equation",
        "Mathematics",
        "Explain the steps and solution of 2x + 3 = 11.",
        (
            c(
                "subtract three",
                "Subtract three from both sides to obtain 2x = 8.",
                "Removing 3 equally from both sides leaves 2x equal to 8.",
                "The equation becomes 2x = 8 after subtracting 3 on each side.",
                "Subtracting three gives 2x = 14.",
            ),
            c(
                "divide two",
                "Divide both sides by two to isolate x.",
                "Dividing the equation 2x = 8 by 2 gives x alone.",
                "Apply division by two to both sides of 2x = 8.",
                "Multiply both sides of 2x = 8 by two to isolate x.",
            ),
            c(
                "solution four",
                "The solution is x = 4.",
                "The value of x is four.",
                "x equals 4 and satisfies the original equation.",
                "The solution of 2x + 3 = 11 is x = 7.",
            ),
        ),
    ),
    Topic(
        "math-mean",
        "Mathematics",
        "Explain how to calculate the arithmetic mean, its use of all values, and sensitivity to outliers.",
        (
            c(
                "mean formula",
                "The mean is the sum of the values divided by their count.",
                "Add all observations and divide by the number of observations.",
                "Arithmetic mean equals total divided by sample size.",
                "The arithmetic mean is always the largest value.",
            ),
            c(
                "all values",
                "Every numerical observation contributes to the mean.",
                "The mean calculation includes all the data values.",
                "All observations enter the total used for the mean.",
                "Calculating the mean ignores every value except the middle one.",
            ),
            c(
                "outlier sensitivity",
                "An extreme outlier can pull the mean toward it.",
                "The arithmetic mean is sensitive to unusually large or small values.",
                "Changing a value to an extreme can substantially change the mean.",
                "Outliers can never affect an arithmetic mean.",
            ),
        ),
    ),
    Topic(
        "math-probability",
        "Mathematics",
        "Describe probability for equally likely finite outcomes, its range, and addition for disjoint events.",
        (
            c(
                "equally likely ratio",
                "Probability equals favorable outcomes divided by all equally likely outcomes.",
                "For a finite uniform sample space, use favorable count over total count.",
                "Count the desired equally likely outcomes and divide by the sample-space size.",
                "For equally likely outcomes, probability is total count divided by favorable count.",
            ),
            c(
                "probability range",
                "A probability lies between zero and one inclusive.",
                "Probability cannot be negative or exceed 1.",
                "Valid probability values satisfy 0 <= p <= 1.",
                "A valid probability may equal negative five.",
            ),
            c(
                "disjoint addition",
                "For disjoint events, the probability of either is the sum of their probabilities.",
                "Mutually exclusive event probabilities add when considering their union.",
                "If two events cannot both occur, add their probabilities for either event.",
                "For disjoint events, always multiply their probabilities to find their union.",
            ),
        ),
    ),
    Topic(
        "math-area",
        "Mathematics",
        "Give the rectangle area formula, its units, and the effect of doubling only the length.",
        (
            c(
                "rectangle formula",
                "Rectangle area equals length times width.",
                "Multiply the two perpendicular side lengths to find rectangle area.",
                "The formula for the area is A = l * w.",
                "Rectangle area always equals length plus width.",
            ),
            c(
                "square units",
                "Area is expressed in square units.",
                "A surface area uses squared length units such as m^2.",
                "Units like square centimetres describe rectangle area.",
                "Area is measured only in seconds.",
            ),
            c(
                "length doubling",
                "Doubling length at fixed width doubles area.",
                "The area becomes twice as large if only the rectangle's length doubles.",
                "At constant width, area is directly proportional to length.",
                "Doubling length while width stays fixed quadruples the area.",
            ),
        ),
    ),
    Topic(
        "computing-algorithm",
        "Computing",
        "State three key properties of a useful terminating algorithm.",
        (
            c(
                "ordered steps",
                "An algorithm is an ordered sequence of steps.",
                "A step-by-step procedure describes an algorithm.",
                "An algorithm specifies a sequence of instructions.",
                "An algorithm is only an unordered collection of random actions.",
            ),
            c(
                "unambiguous",
                "Algorithm instructions should be unambiguous.",
                "Each step must have a clearly defined meaning.",
                "Precise instructions make an algorithm executable.",
                "Each algorithm step must intentionally have no defined meaning.",
            ),
            c(
                "termination",
                "A terminating algorithm finishes after finitely many steps.",
                "The procedure eventually stops after a finite number of operations.",
                "A terminating algorithm reaches an end in finite time.",
                "A terminating algorithm must run forever without stopping.",
            ),
        ),
    ),
    Topic(
        "computing-binary",
        "Computing",
        "Describe binary digits, place values, and a bit.",
        (
            c(
                "two digits",
                "Binary notation uses the digits zero and one.",
                "The binary numeral system has two digit symbols: 0 and 1.",
                "Only 0 and 1 are used as binary digits.",
                "Binary notation requires all ten decimal digits.",
            ),
            c(
                "powers two",
                "Binary place values are powers of two.",
                "Each binary position has a weight based on a power of 2.",
                "Moving one place left doubles the binary place value.",
                "Every binary position has a weight based only on powers of ten.",
            ),
            c(
                "bit",
                "A bit is one binary digit.",
                "One zero-or-one digit is called a bit.",
                "A single binary symbol represents one bit.",
                "A bit always consists of eight complete bytes.",
            ),
        ),
    ),
    Topic(
        "computing-loop",
        "Computing",
        "Explain repetition, termination conditions, and infinite loops.",
        (
            c(
                "repetition",
                "A loop repeats a block of instructions.",
                "Loops execute the same code block repeatedly.",
                "Iteration allows instructions to run more than once.",
                "A loop can never execute a code block more than once.",
            ),
            c(
                "termination condition",
                "A condition-controlled loop stops when its continuation condition is false.",
                "In a while loop, a false continuation test ends repetition.",
                "A while loop terminates when its condition no longer holds.",
                "A while loop always stops only when its condition becomes true.",
            ),
            c(
                "infinite loop",
                "A loop may run indefinitely if its continuation condition never becomes false.",
                "Failure to reach a stopping condition can cause an infinite loop.",
                "An endlessly true while condition can prevent loop termination.",
                "An infinite loop is a loop that always executes exactly once.",
            ),
        ),
    ),
    Topic(
        "computing-function",
        "Computing",
        "Describe function reuse, parameters, and return values.",
        (
            c(
                "reusable code",
                "A function groups reusable instructions.",
                "Functions allow a block of code to be called repeatedly.",
                "Reusable code can be organized inside a function.",
                "Functions prohibit all reuse of their code.",
            ),
            c(
                "parameters",
                "Function parameters receive input values.",
                "Arguments supply values to a function's parameters.",
                "Parameters let callers pass data into a function.",
                "Function parameters can never receive any input.",
            ),
            c(
                "return value",
                "A return value passes a result back to the caller.",
                "A function can return its computed output to calling code.",
                "Returning a value communicates a function's result.",
                "A returned value is always erased before the caller can receive it.",
            ),
        ),
    ),
    Topic(
        "computing-list",
        "Computing",
        "Describe Python list order, the first index, and len().",
        (
            c(
                "ordered collection",
                "A Python list is an ordered collection of items.",
                "Lists retain a sequence of elements in Python.",
                "A Python list stores elements in a defined order.",
                "Python lists never preserve an order of elements.",
            ),
            c(
                "zero index",
                "The first Python list element has index zero.",
                "Python list indexing begins at 0.",
                "Index 0 selects the first list item.",
                "The first Python list index is always one.",
            ),
            c(
                "list length",
                "len() returns the number of items in a list.",
                "The length of a Python list counts its elements.",
                "Using len on a list gives its item count.",
                "len() always returns the value of the last list element.",
            ),
        ),
    ),
    Topic(
        "computing-debug",
        "Computing",
        "Describe locating, correcting, and checking a software defect.",
        (
            c(
                "locate cause",
                "Debugging involves locating the cause of a program defect.",
                "A debugger helps identify where and why a fault occurs.",
                "Find the source of an incorrect program behavior.",
                "Debugging requires never examining the cause of a fault.",
            ),
            c(
                "correct defect",
                "Correct the code or configuration that causes the defect.",
                "Fix the underlying fault rather than only hiding its symptom.",
                "A debugging correction should address the actual source of the error.",
                "Every software fault is fixed by adding another unrelated fault.",
            ),
            c(
                "retest",
                "Run tests again to check the fix and detect regressions.",
                "Retesting verifies corrected behavior and checks existing functionality.",
                "After a correction, tests confirm the defect is resolved.",
                "After debugging, testing is always unnecessary.",
            ),
        ),
    ),
)
