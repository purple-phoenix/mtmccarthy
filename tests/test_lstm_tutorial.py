import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


def test_lstm_tutorial_passes_both_callbacks_to_model_fit():
    article = Path(__file__).resolve().parents[1] / 'content/blog/time-series-prediction-with-lstm.md'
    section = article.read_text(encoding='utf-8').split('### Learning Rate Scheduling\n', 1)[1]
    example = re.search(r'^```python\n(.*?)^```$', section, re.MULTILINE | re.DOTALL)[1]

    # Run the optional fit example with the variables from PricePredictor.train().
    model = Mock()
    early_stopping = object()
    reduce_lr = Mock()
    namespace = {
        'self': SimpleNamespace(model=model),
        'early_stopping': early_stopping,
        'X_train': 'X_train',
        'y_train': 'y_train',
        'X_val': 'X_val',
        'y_val': 'y_val',
        'epochs': 7,
        'batch_size': 32,
    }
    callbacks_module = SimpleNamespace(ReduceLROnPlateau=reduce_lr)
    with patch.dict(sys.modules, {'tensorflow.keras.callbacks': callbacks_module}):
        exec(compile(example, str(article), 'exec'), namespace)

    model.fit.assert_called_once()
    kwargs = model.fit.call_args.kwargs
    assert kwargs['validation_data'] == ('X_val', 'y_val')
    assert kwargs['callbacks'] == [early_stopping, reduce_lr.return_value]
