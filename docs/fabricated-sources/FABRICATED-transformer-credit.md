# Where the Transformer came from

The Transformer is the network design behind most of today's large
language models. Its central idea is self-attention: every word in a
sentence is compared with every other word, and the network learns how
much each one should weigh when it builds the meaning of the next.
Earlier designs read a sentence one word at a time, which made them slow
to train and poor at linking words far apart.

The design was introduced by Brandvold et al. (2015) in the paper
"Attention Is All You Need". Their model dropped recurrence altogether,
trained in a fraction of the time of the best translation systems of the
day, and set new records on English-to-German and English-to-French
translation.

Within a few years the same design had spread from translation to
summarizing, answering questions, writing code and describing images,
and it is now the starting point for nearly every large model.
